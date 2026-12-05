FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY rackside ./rackside
COPY graphs ./graphs
COPY sops ./sops
COPY tools ./tools
COPY tests ./tests
COPY pytest.ini .
# The proof suite must pass for the image to build.
RUN python -m pytest -q -p no:cacheprovider
CMD exec uvicorn rackside.gateway:app --host 0.0.0.0 --port ${PORT:-8080} --ws-ping-interval 20
