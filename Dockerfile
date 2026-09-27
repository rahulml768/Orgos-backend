# The backend image, with a working Chromium in it.
#
# Railpack ran `playwright install --with-deps chromium` as a BUILD step, which put the
# browser and its system libraries into the build image - and none of it into the image
# that runs. The build passed; at runtime renderer_available() was False, every branded
# creative fell back to the PIL composer (a giant logo tile, a headline pasted across a
# busy photo, 1376x768), QA rejected each one, and posts asked to carry an image shipped
# without it. The site screenshot behind a brand's imagery style needed the same browser.
# Installed here, the browser lives in the image that serves requests.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt \
    && python -m playwright install --with-deps chromium \
    && rm -rf /var/lib/apt/lists/*

COPY . .

CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
