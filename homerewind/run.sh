#!/usr/bin/with-contenv bashio
# shellcheck shell=bash
# HomeRewind entry point: snapshot on start, then whenever tracked files change
# (debounced), plus a slow fallback snapshot every `snapshot_interval` minutes.
# The same process serves the web UI on the ingress port; it only accepts
# requests from the Supervisor's ingress gateway. With `rollback` on, the UI can
# restore single items through the Home Assistant API.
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

ALERT="$(bashio::config 'alert_threshold' '3')"
if ! [[ "${ALERT}" =~ ^[0-9]+$ ]]; then
    bashio::log.warning "Invalid alert_threshold '${ALERT}', using 3"
    ALERT=3
fi

# Missing in options saved before 0.7.0: on by default.
IMPACT=()
if [[ "$(bashio::config 'impact_notify' 'true')" == "true" ]]; then
    IMPACT=(--impact-notify)
fi

# Last-snapshot sensor and the homerewind_snapshot event; on by default.
INTEGRATION=()
if [[ "$(bashio::config 'ha_integration' 'true')" == "true" ]]; then
    INTEGRATION=(--ha-integration)
fi

ROLLBACK=()
if bashio::config.true 'rollback'; then
    ROLLBACK=(--rollback)
fi

# Extra YAML files to track (e.g. packages/*.yaml); validated by homerewind.
EXTRA=()
if bashio::config.has_value 'extra_files'; then
    while IFS= read -r pattern; do
        if [[ -n "${pattern}" ]]; then
            EXTRA+=(--extra "${pattern}")
        fi
    done <<< "$(bashio::config 'extra_files')"
fi

exec homerewind --source /homeassistant --repo /data/repo "${EXTRA[@]}" \
    watch --mode "${MODE}" --interval "${INTERVAL}" --show-log 5 \
    --alert-threshold "${ALERT}" "${IMPACT[@]}" "${INTEGRATION[@]}" \
    --ui-port 8099 --ui-allow 172.30.32.2 "${ROLLBACK[@]}"
