ARG PYTHON_VERSION=3.12
ARG PYTHON_VARIANT=bookworm
FROM python:${PYTHON_VERSION}-${PYTHON_VARIANT}

WORKDIR /app

# Zavislosti serveru (FastAPI, uvicorn, pyjwt, ...). Balicky pydantic-ai slouzi jen
# pro lokalni AI agenta (src/AgentDefinitions) a do image se neinstaluji.
COPY pyproject.toml README.md requirements.txt ./
RUN python -m pip install --upgrade pip \
    && grep -v '^pydantic-ai' requirements.txt > requirements.docker.txt \
    && python -m pip install --no-cache-dir -r requirements.docker.txt

COPY src ./src
# Demo/seed data cte src/DBDefinitions/seed.py z ./systemdata.json (relativne k /app).
COPY main.py systemdata.json ./
RUN python -m pip install --no-cache-dir -e .

RUN groupadd --system app \
    && useradd --system --gid app --home-dir /app --no-create-home --shell /usr/sbin/nologin app \
    && chown -R app:app /app

USER app

EXPOSE 8000

# Federacni subgraf: GraphQL endpoint na /gql (viz main.py).
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
