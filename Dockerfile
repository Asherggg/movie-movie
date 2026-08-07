# 猫眼「奥德赛」排片监控 - Docker 镜像
# 适配轻量云服务器（2核2G），使用 slim 基础镜像（约 150MB）
#
# 拉取基础镜像：优先用国内 registry 加速，避免 docker.io 被墙。
# docker.io/library/python 在国内常报 "not found"，故改用国内镜像源。
# 若配置了 daemon.json 镜像加速器，标准 FROM python:3.12-slim 也可走加速器。
FROM swr.cn-north-4.myhuaweicloud.com/library/python:3.12-slim
# 备选（取消注释替换上一行）：
# FROM hub-mirror.c.163.com/library/python:3.12-slim
# FROM docker.m.daocloud.io/library/python:3.12-slim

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
