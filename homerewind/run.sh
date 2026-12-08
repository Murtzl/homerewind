#!/usr/bin/with-contenv bashio
# shellcheck shell=bash
# HomeRewind main loop: take a snapshot every `snapshot_interval` minutes.
# The CLI is silent unless a commit was made or something went wrong.

INTERVAL="$(bashio::config 'snapshot_interval')"
if ! [[ "${INTERVAL}" =~ ^[0-9]+$ ]] || (( INTERVAL < 1 )); then
    bashio::log.warning "Invalid snapshot_interval '${INTERVAL}', using 5 minutes"
    INTERVAL=5
fi

bashio::log.info "HomeRewind started, snapshot every ${INTERVAL} minute(s)"

while true; do
    if ! homerewind --source /homeassistant --repo /data/repo snapshot --show-log 5; then
        bashio::log.error "Snapshot failed, retrying in ${INTERVAL} minute(s)"
    fi
    sleep "$(( INTERVAL * 60 ))"
done
