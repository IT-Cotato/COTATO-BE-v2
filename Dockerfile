# Java 17 런타임 환경을 기반 이미지로 사용
FROM eclipse-temurin:17-jre-jammy

# 필수 패키지 설치 (헬스체크를 위한 curl)
RUN apt-get update && \
    apt-get install -y curl && \
    rm -rf /var/lib/apt/lists/*

# 빌드된 JAR 파일의 경로를 변수로 정의
ARG JAR_FILE=build/libs/*.jar

# Docker가 기존 운영 컨테이너의 빈 작업 디렉터리를 덮어쓰지 않도록 절대 경로를 쓴다.
COPY ${JAR_FILE} /app/app.jar

# 기존 운영 컨테이너가 유지하는 절대 경로도 동일한 JAR을 가리키게 한다.
RUN ln -s /app/app.jar /app.jar

# 애플리케이션 포트 노출
EXPOSE 8080

# 컨테이너 시간대와 JVM 기본 시간대를 같은 한국 기준으로 유지한다.
ENV TZ=Asia/Seoul

# 자동 배포가 커밋과 빌드를 구분하고, 자기가 만든 이미지만 정리할 때 쓴다.
ARG REVISION=local
ARG BUILD_ID=local
LABEL org.opencontainers.image.source="https://github.com/IT-Cotato/COTATO-BE-v2" \
      org.opencontainers.image.revision="$REVISION" \
      cotato.homepage.build="github-actions-api" \
      cotato.homepage.build-id="$BUILD_ID"

# 컨테이너 실행 시 Java 애플리케이션 시작
ENTRYPOINT ["java", \
    "-Djava.security.egd=file:/dev/./urandom", \
    "-Duser.timezone=Asia/Seoul", \
    "-jar", \
    "/app/app.jar"]
