# The browser version (docs/browser.md). The desktop app doesn't use this file.
FROM ubuntu:24.04

# Python, what Qt needs to draw without a screen, and a font with every symbol the app shows
RUN apt-get update && apt-get install -y --no-install-recommends \
      python3 python3-venv ca-certificates tzdata \
      libegl1 libgl1 libxkbcommon0 libdbus-1-3 libfontconfig1 libglib2.0-0t64 fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/* && python3 -m venv /venv
ENV PATH=/venv/bin:$PATH

WORKDIR /app
COPY pyproject.toml ./
# The app only uses Qt's core parts; the full PySide6 package adds about 500 MB (a web engine, 3D, ...)
RUN python -c "import tomllib; p = tomllib.load(open('pyproject.toml', 'rb'))['project']; \
print('\n'.join(d.replace('PySide6', 'PySide6-Essentials') for d in p['dependencies'] + p['optional-dependencies']['web']))" > /tmp/needs.txt \
    && pip install --no-cache-dir --disable-pip-version-check -r /tmp/needs.txt
COPY README.md ./
COPY src ./src
RUN pip install --no-cache-dir --disable-pip-version-check --no-deps .

ENV PYTHONUNBUFFERED=1 \
    QT_QPA_PLATFORM=offscreen \
    VALUEWORKBENCH_HOME=/data \
    MALLOC_ARENA_MAX=2
CMD ["python", "-m", "valueworkbench.web"]
