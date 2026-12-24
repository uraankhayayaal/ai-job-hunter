# syntax=docker/dockerfile:1
FROM mcr.microsoft.com/playwright:v1.64.1-noble

USER root
RUN apt-get update \
 && apt-get install -y --no-install-recommends xvfb x11vnc x11-utils curl \
 && rm -rf /var/lib/apt/lists/*

COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

USER pwuser

EXPOSE 9222 5901
ENTRYPOINT ["/entrypoint.sh"]
