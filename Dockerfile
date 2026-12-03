FROM python:3.11-slim
WORKDIR /app
COPY pyproject.toml ./
COPY config.toml ./
COPY src ./src
RUN pip install --no-cache-dir . && useradd --create-home bot
USER bot
ENV PYTHONUNBUFFERED=1
ENTRYPOINT ["algo-trading"]
CMD ["trade"]
