#!/usr/bin/with-contenv bashio
# shellcheck shell=bash
# HomeRewind entry point: snapshot on start, then whenever tracked files change
# (debounced), plus a slow fallback snapshot every `snapshot_interval` minutes.
# The CLI prints one startup line and is otherwise silent unless a commit was
# made or something went wrong.

INTERVAL="$(bashio::config 'snapshot_interval' '60')"
if ! [[ "${INTERVAL}" =~ ^[0-9]+$ ]] || (( INTERVAL < 1 )); then
    bashio::log.warning "Invalid snapshot_interval '${INTERVAL}', using 60 minutes"
    INTERVAL=60
fi

MODE="$(bashio::config 'watch_mode' 'auto')"
case "${MODE}" in
    auto|inotify|polling) ;;
    *)
        bashio::log.warning "Invalid watch_mode '${MODE}', using auto"
        MODE=auto
        ;;
esac

exec homerewind --source /homeassistant --repo /data/repo \
    watch --mode "${MODE}" --interval "${INTERVAL}" --show-log 5
