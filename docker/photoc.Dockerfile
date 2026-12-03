FROM ghcr.io/egrissino/photoc:latest

RUN mkdir -p /run/pix-photoc /photoc-sessions /opt/pix
RUN chown 1000:1000 /run/pix-photoc /photoc-sessions
COPY server/photoc_bridge.py /opt/pix/photoc_bridge.py

USER 1000:1000
WORKDIR /photoc-sessions
ENTRYPOINT ["python3", "/opt/pix/photoc_bridge.py"]
