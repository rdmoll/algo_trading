FROM python:3.11-slim
WORKDIR /app
# Install the exact locked packages first. Checksums reject changed downloads.
COPY requirements.lock ./
RUN pip install --no-cache-dir --require-hashes -r requirements.lock
COPY pyproject.toml ./
COPY config.toml config-*.toml ./
COPY src ./src
RUN pip install --no-cache-dir --no-deps . && pip check && useradd --create-home bot
USER bot
ENV PYTHONUNBUFFERED=1
ENTRYPOINT ["algo-trading"]
CMD ["trade"]
