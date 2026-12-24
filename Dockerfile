FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Shanghai \
    HOME=/tmp

# ffmpeg 包提供 ffprobe，用于确认真实视频流
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg tzdata \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY config ./config

# 不依赖宿主机 umask：确保非 root 用户可读应用与默认配置
RUN chmod -R a+rX /app

# 非 root 运行；与宿主机 appdata 目录属主保持一致（compose 中可通过 PUID/PGID 覆盖）
USER 1000:1001

EXPOSE 8080

CMD ["python", "-m", "app.web", "--config", "/app/config/config.yaml", "--rules", "/app/config/rules.yaml"]
