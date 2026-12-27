FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76 AS python

# The voice that reads answers aloud (docs/adr/0019-voice-on-the-server.md).
FROM python AS voice
ADD --checksum=sha256:82fa96f91c4ef8abaae3a14a3f4153facf88bed821d1f7331cec2700f432c427 \
    https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/sherpa-onnx-supertonic-3-tts-int8-2026-05-11.tar.bz2 \
    /voice.tar.bz2
RUN python -m tarfile -e /voice.tar.bz2 /voice && mv /voice/*/ /opt/speech
# The license of the model, which has to go with every copy of it.
ADD --chmod=644 --checksum=sha256:0d944a9110fed9a9602d60e0423a272903e7bd21ab060490774efc77c2275e9f \
    https://huggingface.co/Supertone/supertonic-3/resolve/3cadd1ee6394adea1bd021217a0e650ede09a323/LICENSE \
    /opt/speech/MODEL_LICENSE

FROM python

COPY --from=ghcr.io/astral-sh/uv:0.13.5@sha256:32a7bb39b496babbd997b0a39a4d66c126bdaf5661b302bf6f06abda8deca6ff /uv /usr/local/bin/uv

# Keep the virtualenv outside /srv so bind-mounting source never shadows it.
ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_COMPILE_BYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH"

WORKDIR /srv

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY --from=voice /opt/speech /opt/speech

COPY alembic.ini ./
COPY alembic ./alembic
COPY app ./app

RUN useradd --system --uid 10001 cielith
USER cielith

EXPOSE 8000
# --no-proxy-headers: uvicorn must not trust X-Forwarded-For itself; the app does that
# only for TRUSTED_PROXY_IPS (see docs/architecture/SECURITY.md).
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-proxy-headers"]
