FROM python:3.13-slim-trixie@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7
WORKDIR /opt/ai-os
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 AIOS_HELPER_AUTO=0 \
    HOME=/home/demo AIOS_HOME=/state/workspace AIOS_KEY_DIR=/secrets/keys AIOS_AGENT_ROOT=/agent/files
RUN useradd -m -u 12001 demo && install -d -o demo -g demo -m 700 /state /secrets /agent
COPY system/*.py ./system/
COPY web/ ./web/
COPY macos/container/demo.py ./
USER 12001:12001
RUN python -m system.pqcrypto
HEALTHCHECK --start-period=5s --interval=10s --timeout=4s --retries=4 \
  CMD ["python","-c","import json,urllib.request; assert json.load(urllib.request.urlopen('http://127.0.0.1:8765/api/health',timeout=2))['app']=='ai-os'"]
CMD ["python","-B","demo.py"]
