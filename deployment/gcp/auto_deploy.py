#!/usr/bin/env python3
"""Deploy the published homepage API image when it changes. Run every minute by a systemd timer on the VM.

Run by hand with --rollback to return to the previous version kept on this VM.
"""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

IMAGE = 'ghcr.io/it-cotato/cotato-homepage-backend:production'
DEPLOY = '/usr/local/libexec/cotato-homepage-api-image-deploy.py'
API_PORT = '13702'
STATE = Path('/var/lib/cotato/homepage-api-auto-deploy')
# Shared with the frontend automation: each deploy tool rolls back if another container changes meanwhile.
LOCK = '/run/lock/cotato-homepage-auto-deploy.lock'
# Only images carrying this label, and containers created from them, are ever cleaned up.
BUILD_LABEL = 'cotato.homepage.build=github-actions-api'


def log(message):
    print('[homepage-api-auto-deploy] ' + message, flush=True)


def docker(*args, timeout=60):
    result = subprocess.run(['docker', *args], capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError('docker ' + args[0] + ' failed: ' + result.stderr.strip()[-300:])
    return result.stdout.strip()


def pull():
    """The image is public, so pull anonymously and never touch saved registry logins."""
    with tempfile.TemporaryDirectory(prefix='cotato-empty-docker-config-') as config:
        result = subprocess.run(['docker', '--config', config, 'pull', '--quiet', IMAGE],
                                capture_output=True, text=True, timeout=600)
    if result.returncode:
        raise RuntimeError('Image pull failed: ' + result.stderr.strip()[-300:])


def inspect_one(kind, name):
    return json.loads(docker(kind, 'inspect', name))[0]


def running_api():
    ids = docker('ps', '--no-trunc', '--quiet', '--filter', 'publish=' + API_PORT).split()
    if len(ids) != 1:
        raise RuntimeError('Exactly one running homepage API is expected.')
    return inspect_one('container', ids[0])


def check_startup(current, image_id):
    """The deploy tool keeps the running startup command, so its program and JAR must exist in the new image."""
    config = current['Config']
    startup = (config.get('Entrypoint') or []) + (config.get('Cmd') or [])
    if '-jar' not in startup[:-1]:
        raise RuntimeError('The running API has no explicit JAR startup.')
    try:
        docker('run', '--rm', '--network', 'none', '--user', config.get('User') or '0',
               '--workdir', config.get('WorkingDir') or '/', '--entrypoint', 'sh', image_id,
               '-c', 'command -v "$1" >/dev/null && test -r "$2"', 'sh', startup[0], startup[startup.index('-jar') + 1])
    except RuntimeError as error:
        raise RuntimeError('The new image cannot use the running startup command; the current API keeps running. '
                           + str(error))


def run_deploy(image_id, release, mode):
    return subprocess.run([DEPLOY, '--automatic', '--image', image_id, '--release', release, mode],
                          timeout=600).returncode == 0


def clean_up(current):
    """Keep the running API and its newest automatic backup; drop older ones this automation created."""
    images = set(docker('images', '--no-trunc', '--quiet', '--filter', 'label=' + BUILD_LABEL).split())
    prefix = current['Name'].lstrip('/') + '-backup-'
    ids = docker('ps', '--all', '--no-trunc', '--quiet', '--filter', 'status=exited').split()
    # Container labels are inherited from the previous release, so only the image tells who built it.
    backups = [c for c in (inspect_one('container', i) for i in ids)
               if c['Name'].lstrip('/').startswith(prefix) and c['Image'] in images]
    backups.sort(key=lambda c: c['State']['FinishedAt'], reverse=True)
    for old in backups[1:]:
        docker('rm', old['Id'])
    # Docker refuses to remove an image any container still uses, so the backup's image is safe.
    for image_id in images - {current['Image']} - {c['Image'] for c in backups[:1]}:
        try:
            docker('image', 'rm', image_id)
        except RuntimeError:
            log('An unused image could not be removed and was left in place.')


def run():
    STATE.mkdir(parents=True, exist_ok=True)
    failed_mark = STATE / 'failed-image'
    pull()
    image = inspect_one('image', IMAGE)
    image_id = image['Id']
    current = running_api()
    if current['Image'] == image_id:
        return
    # A version that already failed is not retried, so one bad release cannot restart the API every minute.
    if failed_mark.exists() and failed_mark.read_text().strip() == image_id:
        return
    revision = ((image.get('Config') or {}).get('Labels') or {}).get('org.opencontainers.image.revision', '')
    if not re.fullmatch(r'[0-9a-f]{40}', revision):
        raise RuntimeError('The published image has no source revision.')
    release = 'main-' + revision[:12]
    log('New version found: ' + release)
    # Refused checks have not touched the API, so try again next minute.
    check_startup(current, image_id)
    if not run_deploy(image_id, release, '--check'):
        raise RuntimeError('Preflight was refused; the current API keeps running.')
    # Recorded before the replacement, so an interrupted attempt also counts as failed.
    failed_mark.write_text(image_id + '\n')
    if not run_deploy(image_id, release, '--apply'):
        raise RuntimeError('Deployment failed and will not be retried. After fixing the cause, delete '
                           + str(failed_mark) + ' or release a new version.')
    failed_mark.unlink()
    log('Deployed ' + release)
    clean_up(running_api())


def rollback():
    """Return to the version that ran before, including the manual release replaced by the first automatic one."""
    current = running_api()
    published = inspect_one('image', IMAGE)['Id']
    prefix = current['Name'].lstrip('/') + '-backup-'
    ids = docker('ps', '--all', '--no-trunc', '--quiet', '--filter', 'status=exited').split()
    backups = [c for c in (inspect_one('container', i) for i in ids)
               if c['Name'].lstrip('/').startswith(prefix) and c['Image'] not in (current['Image'], published)]
    if not backups:
        raise RuntimeError('No earlier version is kept on this VM.')
    target = max(backups, key=lambda c: c['State']['FinishedAt'])
    log('Rolling back to ' + target['Name'].lstrip('/') + ' ' + target['Image'])
    # The timer skips this published image from now on and resumes with the next release.
    STATE.mkdir(parents=True, exist_ok=True)
    (STATE / 'failed-image').write_text(published + '\n')
    if not run_deploy(target['Image'], 'rollback-' + target['Image'][7:19], '--apply'):
        raise RuntimeError('Rollback failed. Check which version is running before trying again.')
    log('Rolled back. The database is not changed.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rollback', action='store_true', help='Return to the previous version kept on this VM.')
    action = rollback if parser.parse_args().rollback else run
    if os.geteuid() != 0:
        raise SystemExit('Run this with administrator privileges.')
    with open(LOCK, 'w') as lock:
        # Wait for a frontend run to finish; systemd bounds the total time.
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            action()
        except (RuntimeError, OSError, subprocess.TimeoutExpired) as error:
            log(str(error))
            raise SystemExit(1)


if __name__ == '__main__':
    main()
