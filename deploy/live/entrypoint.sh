#!/bin/sh
set -eu

active="$(cat /etc/haproxy/live/active 2>/dev/null || printf a)"
case "$active" in
    a) wa=100; wb=0 ;;
    b) wa=0; wb=100 ;;
    *)
        printf 'invalid live slot: %s\n' "$active" >&2
        exit 1
        ;;
esac

sed -e "s/__W_A__/$wa/g" -e "s/__W_B__/$wb/g" \
    /usr/local/etc/haproxy/haproxy.cfg.template > /etc/haproxy/haproxy.cfg
exec haproxy -W -db -f /etc/haproxy/haproxy.cfg
