# syntax=docker/dockerfile:1
# Build context — корень репозитория (docker-compose: context: .).
FROM mcr.microsoft.com/playwright:v1.64.1-noble

USER root
RUN apt-get update \
 && apt-get install -y --no-install-recommends xvfb x11vnc x11-utils curl novnc websockify python3-pip \
 && rm -rf /var/lib/apt/lists/* \
 && chown 1000:1000 /home/pwuser

RUN pip3 install --break-system-packages playwright==1.64.1

COPY infra/docker/browser/entrypoint.sh /entrypoint.sh
COPY core/browser/sidecar.py /opt/hh-sidecar/sidecar.py
COPY infra/docker/browser/control_service.py /opt/hh-sidecar/control_service.py
RUN chmod +x /entrypoint.sh

USER pwuser

EXPOSE 9222 5901 9230
ENTRYPOINT ["/entrypoint.sh"]
