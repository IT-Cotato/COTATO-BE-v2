"""Test when the automatic API deployment acts, retries, stops and cleans up, without Docker or production."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('homepage_api_auto_deploy', ROOT / 'auto_deploy.py')
auto = importlib.util.module_from_spec(spec)
spec.loader.exec_module(auto)

NEW = 'sha256:' + 'b' * 64
IMAGE = {'Id': NEW, 'Config': {'Labels': {'org.opencontainers.image.revision': 'c' * 40}}}


class AutoDeployTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='homepage-api-auto-deploy-')
        self.addCleanup(temporary.cleanup)
        self.mark = Path(temporary.name) / 'failed-image'
        self.current = {'Image': 'sha256:' + 'a' * 64, 'Name': '/homepage-api'}
        self.modes = []
        self.results = {'--check': True, '--apply': True}
        self.startup_error = None

        def deploy(image_id, release, mode):
            self.assertEqual((image_id, release), (NEW, 'main-' + 'c' * 12))
            self.modes.append(mode)
            return self.results[mode]

        def check_startup(current, image_id):
            if self.startup_error:
                raise self.startup_error

        for name, value in {'STATE': self.mark.parent, 'pull': lambda: None, 'log': lambda message: None,
                            'inspect_one': lambda kind, name: IMAGE, 'running_api': lambda: self.current,
                            'check_startup': check_startup, 'run_deploy': deploy,
                            'clean_up': lambda current: self.modes.append('clean')}.items():
            patcher = patch.object(auto, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_new_image_is_deployed_once_then_cleaned(self):
        """새 이미지는 사전 검사, 교체, 정리 순서로 처리한다."""
        auto.run()
        self.assertEqual(self.modes, ['--check', '--apply', 'clean'])
        self.assertFalse(self.mark.exists())

    def test_running_image_is_left_alone(self):
        """이미 실행 중인 이미지면 아무것도 하지 않는다."""
        self.current['Image'] = NEW
        auto.run()
        self.assertEqual(self.modes, [])

    def test_failed_image_is_not_retried(self):
        """교체에 실패한 이미지는 다음 실행에서 건너뛴다."""
        self.results['--apply'] = False
        with self.assertRaises(RuntimeError):
            auto.run()
        auto.run()
        self.assertEqual(self.modes, ['--check', '--apply'])

    def test_refused_check_is_retried(self):
        """사전 검사 거부는 API를 바꾸지 않았으므로 다음에 다시 시도한다."""
        self.results['--check'] = False
        for _ in range(2):
            with self.assertRaises(RuntimeError):
                auto.run()
        self.assertEqual(self.modes, ['--check', '--check'])
        self.assertFalse(self.mark.exists())

    def test_incompatible_startup_never_reaches_the_deploy_tool(self):
        """새 이미지에 지금의 실행 파일이나 JAR이 없으면 API를 멈추지 않는다."""
        self.startup_error = RuntimeError('missing')
        with self.assertRaises(RuntimeError):
            auto.run()
        self.assertEqual(self.modes, [])
        self.assertFalse(self.mark.exists())


class CleanUpTests(unittest.TestCase):
    def test_only_older_automatic_backups_are_removed(self):
        """최근 자동 백업과 수동 배포 백업은 남기고, 이름이 다른 컨테이너는 건드리지 않는다."""
        def container(identifier, name, image, day):
            return {'Id': identifier, 'Name': name, 'Image': image, 'State': {'FinishedAt': '2026-12-' + day}}

        containers = {'new': container('new', '/homepage-api-backup-2', 'i2', '04'),
                      'old': container('old', '/homepage-api-backup-1', 'i1', '03'),
                      'manual': container('manual', '/homepage-api-backup-0', 'manual-image', '02'),
                      'other': container('other', '/something-else', 'i1', '01')}
        removed = []

        def docker(*args, timeout=60):
            if args[0] == 'ps':
                return '\n'.join(containers)
            if args[0] == 'images':
                self.assertIn('label=' + auto.BUILD_LABEL, args)
                return 'i3\ni2\ni1'
            removed.append(args[-1])
            return ''

        with patch.object(auto, 'docker', docker), patch.object(auto, 'inspect_one', lambda kind, name: containers[name]):
            auto.clean_up({'Name': '/homepage-api', 'Image': 'i3'})
        self.assertEqual(removed, ['old', 'i1'])


class RollbackTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='homepage-api-rollback-')
        self.addCleanup(temporary.cleanup)
        self.state = Path(temporary.name)
        self.current = {'Name': '/homepage-api', 'Image': NEW}
        self.deployed = []

    def rollback(self, containers):
        values = {str(i): {'Name': name, 'Image': image, 'State': {'FinishedAt': '2026-12-' + day}}
                  for i, (name, image, day) in enumerate(containers)}
        with patch.multiple(auto, STATE=self.state, log=lambda message: None, running_api=lambda: self.current,
                            docker=lambda *args: '\n'.join(values),
                            inspect_one=lambda kind, name: IMAGE if kind == 'image' else values[name],
                            run_deploy=lambda image, release, mode: self.deployed.append((image, mode)) or True):
            auto.rollback()

    def test_previous_version_returns_and_published_image_is_blocked(self):
        """직전 API로 돌아가고, 타이머가 문제 버전을 다시 배포하지 않게 기록한다."""
        previous, older = 'sha256:' + 'd' * 64, 'sha256:' + 'e' * 64
        self.rollback([('/homepage-api-backup-1', older, '01'), ('/homepage-api-backup-2', previous, '02'),
                       ('/homepage-frontend-backup-3', 'sha256:' + 'f' * 64, '03')])
        self.assertEqual(self.deployed, [(previous, '--apply')])
        self.assertEqual((self.state / 'failed-image').read_text().strip(), NEW)

    def test_second_rollback_does_not_return_to_the_bad_version(self):
        """되돌린 뒤 다시 실행해도 문제 버전으로 돌아가지 않는다."""
        self.current['Image'] = 'sha256:' + 'd' * 64
        with self.assertRaises(RuntimeError):
            self.rollback([('/homepage-api-backup-1', NEW, '03'), ('/homepage-api-backup-2', self.current['Image'], '02')])
        self.assertEqual(self.deployed, [])


if __name__ == '__main__':
    unittest.main()
