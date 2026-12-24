FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY pyproject.toml README.md LICENSE constraints-ci.txt ./
COPY recoverai ./recoverai
RUN python -m pip install -c constraints-ci.txt '.[server,postgres]' && python -m pip check \
    && groupadd --gid 10001 recoverai && useradd --uid 10001 --gid 10001 --no-create-home recoverai \
    && mkdir /data && chown 10001:10001 /data
USER 10001:10001
WORKDIR /data
EXPOSE 8765
CMD ["recoverai", "start", "--host", "0.0.0.0"]
