# Fleet hub image (tier 1 and up). The same code as an edge node; only the
# config differs (node_kind = "cloud", peers with transport = "mailbox").
#
#   docker build -f deploy/Dockerfile -t a2a-fleet .
#   docker run -d --name fleet -p 8765:8765 -v fleet-data:/data \
#       -e FLEET_CONFIG=/data/fleet.toml a2a-fleet
#
# /data holds fleet.toml, the SQLite database and task logs: keep it on a
# persistent volume. Agent CLIs (claude, codex) are not included; a hub can
# route and host conversations without them, and edges do the work.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 FLEET_HOME=/data FLEET_CONFIG=/data/fleet.toml
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir .

RUN useradd --create-home fleet && mkdir /data && chown fleet /data
USER fleet
VOLUME /data
EXPOSE 8765

# Inside a container the bind address is the container's own interface;
# exposure is decided by the port mapping and the security group.
CMD ["fleet", "serve", "--host", "0.0.0.0", "--allow-any-interface"]
