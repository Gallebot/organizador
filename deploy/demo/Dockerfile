FROM python:3.13-slim

RUN useradd --create-home --uid 1000 user
USER user
ENV PATH="/home/user/.local/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    DEMO_MODE=1 ORGANIZADOR_HOST=0.0.0.0 ORGANIZADOR_PORT=7860
WORKDIR /home/user/app

COPY --chown=user:user requirements.txt ./
RUN python -m pip install --user --no-cache-dir -r requirements.txt
COPY --chown=user:user app/*.py ./app/
COPY --chown=user:user app/templates/*.html ./app/templates/
COPY --chown=user:user app/static/*.css app/static/*.js ./app/static/
COPY --chown=user:user app/static/vendor/chart.umd.js app/static/vendor/LICENSE.txt ./app/static/vendor/
COPY --chown=user:user manage.py seed_data.py ./

EXPOSE 7860
CMD ["sh", "-c", "ORGANIZADOR_PORT=\"${PORT:-$ORGANIZADOR_PORT}\" exec python manage.py run"]
