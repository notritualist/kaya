#!/bin/bash
# Сторож: останавливает llama-server при перегреве GPU.
# Сам НЕ перезапускает сервис — это делает только человек вручную.

THRESHOLD=83
INTERVAL=5
SERVICE="llama-server.service"
GPU_ID=0

log() { logger -t gpu-guard "$*"; echo "$(date '+%F %T') $*"; }

log "GPU thermal guard started (threshold=${THRESHOLD}C, interval=${INTERVAL}s)"

while true; do
    TEMP=$(nvidia-smi --query-gpu=temperature.gpu \
           --format=csv,noheader,nounits -i "$GPU_ID" 2>/dev/null)

    if [ -z "$TEMP" ]; then
        log "WARNING: cannot read GPU temperature (driver problem?)"
        sleep "$INTERVAL"
        continue
    fi

    if [ "$TEMP" -ge "$THRESHOLD" ]; then
        if systemctl is-active --quiet "$SERVICE"; then
            log "CRITICAL: GPU ${TEMP}C >= ${THRESHOLD}C — stopping $SERVICE"
            systemctl stop "$SERVICE"
            log "Service stopped. Waiting for manual intervention."
        fi
    fi

    sleep "$INTERVAL"
done
