# Vercel container for Jarvis. SQLite holds the badge registry across deployments.
FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY abi/kernel.toml abi/
COPY server/jarvis/*.py server/jarvis/admin.html server/jarvis/
COPY server/jarvis/scripts/*.py server/jarvis/scripts/
COPY server/jarvis/scripts/screens/*.py server/jarvis/scripts/screens/
COPY server/jarvis/data/badge_builtin16.txt server/jarvis/data/
COPY badge_scripts/lib/*.lua badge_scripts/lib/
COPY deploy/vercel/start.sh deploy/vercel/cloud.toml deploy/vercel/
CMD ["sh", "deploy/vercel/start.sh"]
