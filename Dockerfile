# 猫眼「奥德赛」排片监控 - Docker 镜像
# 适配轻量云服务器（2核2G），使用 slim 基础镜像（约 150MB）
#
# 基础镜像走标准 docker.io：国内服务器需先在 /etc/docker/daemon.json
# 配置镜像加速器（registry-mirrors），见 DEPLOY.md 第5节。
# 配好后 docker pull 会自动走加速器，无需在此写死第三方源。

FROM python:3.12-slim

# 时区设为北京时间（猫眼为北京时区服务，保证日志/时间戳一致）
# PYTHONUNBUFFERED=1 使 docker logs 能实时输出（关闭 stdout 缓冲）
ENV TZ=Asia/Shanghai \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

RUN ln -snf /usr/share/zoneinfo/$TZ /etc/localtime && echo $TZ > /etc/timezone

WORKDIR /app

# 先装依赖（利用 Docker 层缓存：代码改动不会重装依赖）
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    -i https://pypi.tuna.tsinghua.edu.cn/simple

COPY main.py .

RUN mkdir -p /app/logs
VOLUME /app/logs

# 默认抓取间隔见 main.py（10秒）；可用 docker-compose 的 command 覆盖
CMD ["python", "main.py"]
