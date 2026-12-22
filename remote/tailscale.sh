#!/bin/sh
# Remote access through Tailscale: the only process of the `tailscale` service.
#
# The settings page says what it wants in config/remote/wanted.json; this script does it with the
# `tailscale` commands and says what happened in config/remote/status.json. While remote access is
# off it only sleeps: no Tailscale process runs, so nothing can be reached.
#
# Nothing read from a file or from Tailscale is ever run as a command, and every value is checked
# before it is used or written: the name of the machine, the login address (login.tailscale.com
# only), the address (<machine>.<tailnet>.ts.net only). A wanted.json that is missing, damaged or
# not exactly as control/remote.py writes it means "off".
#
# Only `serve` (your own tailnet), never `funnel` (the public internet).
#
# What Tailscale's own output says is thrown away on purpose: it holds the login address, and
# whoever opens that first can put this machine in their own account.
#
# Checked on 2026-12-22 against version 1.106.6 (source: github.com/tailscale/tailscale, tag
# v1.106.6; docs: tailscale.com/docs/reference/tailscale-cli/serve):
# - `serve` passes the browser's Host unchanged and sets X-Forwarded-Proto to https itself,
#   dropping what the client sent (ipn/ipnlocal/serve.go: reverseProxy, addProxyForwardedHeaders).
#   The settings page needs both.
# - The configuration goes in through `serve set-raw`, which replaces all of it at once. The usual
#   `tailscale serve http://web:3000` refuses a target that is not localhost when the kernel does
#   not let the container mark its packets (before Linux 5.17), and it can stop to ask questions.
#   `set-raw` is not in the documentation: check it when you change the version.
# - CertDomains in `status --json` is empty until MagicDNS and HTTPS certificates are both on in
#   the account (tailscale.com/docs/how-to/set-up-https-certificates).
set -u
umask 077
LC_ALL=C
export LC_ALL

DIR=${REMOTE_DIR:-/config/remote}
STATE=${REMOTE_STATE:-/var/lib/tailscale}
RUN=${REMOTE_RUN:-/run/aerarium}
TICK=${REMOTE_TICK:-2}              # seconds between two looks at wanted.json
BEAT=${REMOTE_BEAT:-15}             # looks between two signs of life, and between two checks when active
PATIENCE=${REMOTE_PATIENCE:-30}     # looks without an answer before saying so
SOCKET=$RUN/tailscaled.sock
TARGET=http://web:3000

# ---------------------------------------------------------------- commands in the background

# spawn <name> <command...>: its process id goes in <name>.pid, its exit code in <name>.done.
spawn() {
    job=$1
    shift
    rm -f "${RUN:?}/${job:?}.done"
    : >"$RUN/$job.pid"                  # from here on it counts as running
    (
        trap - TERM INT
        # shellcheck disable=SC2016  # expanded by the inner shell
        sh -c 'echo $$ >"$0"; exec "$@"' "$RUN/$job.pid" "$@" </dev/null >/dev/null 2>&1
        echo $? >"$RUN/$job.code"
        mv "$RUN/$job.code" "$RUN/$job.done"
    ) &
}

ended() { [ -e "$RUN/$1.done" ]; }
running() { [ -e "$RUN/$1.pid" ] && ! ended "$1"; }

# Stop it, by force after 5 seconds. Returns only when it is gone.
halt() {
    left=50
    while running "$1"; do
        pid=
        read -r pid <"$RUN/$1.pid" || :
        if [ -n "$pid" ]; then
            if [ "$left" -gt 0 ]; then kill "$pid" 2>/dev/null; else kill -9 "$pid" 2>/dev/null; fi
        fi
        left=$((left - 1))
        sleep 0.1
    done
    rm -f "${RUN:?}/${1:?}.pid" "${RUN:?}/${1:?}.done"
}

ts() { timeout 8 tailscale --socket="$SOCKET" "$@" 2>/dev/null; }

# --------------------------------------------------------------------------------- the files

is_name() {
    case $1 in '' | -* | *- | *[!a-z0-9-]*) return 1 ;; esac
    [ ${#1} -le 63 ]
}

is_change() {
    case $1 in *[!0-9a-f]*) return 1 ;; esac
    [ ${#1} -eq 16 ]
}

is_login_url() {
    case $1 in https://login.tailscale.com/?*) ;; *) return 1 ;; esac
    case ${1#https://login.tailscale.com/} in *[!A-Za-z0-9/_-]*) return 1 ;; esac
    [ ${#1} -le 200 ]
}

is_address() {
    case $1 in *.*.*.*.* | .* | *..* | *[!a-z0-9.-]*) return 1 ;; ?*.?*.ts.net) ;; *) return 1 ;; esac
    [ ${#1} -le 200 ]
}

# Sets change, on, name and forget. Anything unexpected: off, and `wanted_ok` is no.
read_wanted() {
    change='' on='' name='' forget='' version='' wanted_ok=yes
    if [ ! -f "$DIR/wanted.json" ]; then
        change=none on=false forget=false
        return
    fi
    count=0
    while IFS= read -r line || [ -n "$line" ]; do
        count=$((count + 1))
        [ "$count" -le 7 ] || { wanted_ok=no; break; }
        value=${line#*: }
        value=${value%,}
        text=${value#\"}
        text=${text%\"}
        case $line in
            '{' | '}') ;;
            '  "change": "'*) change=$text ;;
            '  "forget": '*) forget=$value ;;
            '  "name": "'*) name=$text ;;
            '  "on": '*) on=$value ;;
            '  "version": 1') version=1 ;;
            *) wanted_ok=no ;;
        esac
    done <"$DIR/wanted.json"
    case $on in true | false) ;; *) wanted_ok=no ;; esac
    case $forget in true | false) ;; *) wanted_ok=no ;; esac
    { is_name "$name" && is_change "$change" && [ -n "$version" ]; } || wanted_ok=no
    [ "$on$forget" != truetrue ] || wanted_ok=no
    [ "$wanted_ok" = yes ] || { change=damaged on=false forget=false; }
}

# status.json, written only when it says something new; otherwise its time is the sign of life.
say() {
    known=false
    [ ! -e "$STATE/known" ] || known=true
    news="{\"version\": 1, \"change\": \"$change\", \"state\": \"$state\", \"login_url\": \"$login_url\", \"address\": \"$address\", \"error\": \"$error\", \"known\": $known}"
    silent=$((silent + 1))
    if [ "$news" != "$said" ]; then
        { printf '%s\n' "$news" >"$DIR/.status.tmp" && mv "$DIR/.status.tmp" "$DIR/status.json"; } || return
        [ "$state $error" = "$logged" ] || echo "remote access: $state${error:+ ($error)}"
        said=$news logged="$state $error" silent=0
    elif [ "$silent" -ge "$BEAT" ]; then
        touch "$DIR/status.json"
        silent=0
    fi
}

drop_key() { rm -f "${RUN:?}/key" "${DIR:?}/authkey"; }

# -------------------------------------------------------------------------------- Tailscale

start_daemon() {
    rm -f "${SOCKET:?}"
    # Userspace networking: no device, no privilege, and only what `serve` names can be reached.
    # No logs sent to Tailscale.
    spawn daemon tailscaled --tun=userspace-networking --statedir="$STATE" --socket="$SOCKET" \
        --no-logs-no-support
    serving=''
}

# Log in, or connect again when the login is still good. A key is used once, whatever comes of it.
# `up` has no time limit: without internet it waits, and goes on when the network is back.
connect() {
    halt up
    rm -f "${RUN:?}/key"
    with_key=no
    if [ -f "$DIR/authkey" ] && [ ! -L "$DIR/authkey" ]; then
        key=
        read -r key <"$DIR/authkey" || :
        case $key in
            tskey-auth-*[!A-Za-z0-9_-]*) ;;
            tskey-auth-?*) printf '%s\n' "$key" >"$RUN/key" && with_key=yes ;;
        esac
        key=
        rm -f "${DIR:?}/authkey"
        [ "$with_key" = yes ] || key_failed=yes
    fi
    if [ "$with_key" = yes ]; then
        spawn up tailscale --socket="$SOCKET" up --reset --hostname="$name" --accept-dns=false \
            --auth-key="file:$RUN/key"
    else
        spawn up tailscale --socket="$SOCKET" up --reset --hostname="$name" --accept-dns=false
    fi
}

serve() {
    printf '{"TCP":{"443":{"HTTPS":true}},"Web":{"%s:443":{"Handlers":{"/":{"Proxy":"%s"}}}}}\n' \
        "$1" "$TARGET" | ts serve set-raw >/dev/null
}

# Tailscale really serves `web`, at this address, and to the tailnet only.
serves() {
    config=$(ts serve status --json) || return 1
    case $config in *Funnel*) return 1 ;; esac
    case $config in *"\"$1:443\""*"\"Proxy\": \"$TARGET\""*) return 0 ;; esac
    return 1
}

stop_serving() {
    printf '{}\n' | ts serve set-raw >/dev/null
    serving=''
}

# Off means that no Tailscale process is left, whatever the commands before it answered.
stop() {
    drop_key
    halt up
    if running daemon; then
        stop_serving
        ts down >/dev/null
    fi
    halt daemon
    rm -f "${SOCKET:?}"
    serving=''
}

# Out of the account: Tailscale is told, then what this machine knew is deleted in any case.
forget_login() {
    [ -e "$STATE/known" ] || return 0
    start_daemon
    tries=0
    until ts status --json --peers=false >/dev/null; do
        tries=$((tries + 1))
        [ "$tries" -lt 10 ] || break
        sleep "$TICK"
    done
    ts logout >/dev/null || error=not_removed
    halt daemon
    find "${STATE:?}" -mindepth 1 -delete
}

# Reads `tailscale status --json`: indented by two spaces, one field on each line, and a line
# break cannot be inside a value.
look() {
    backend='' auth_url='' domain='' in_domains=no
    answer=$(ts status --json --peers=false) || return 1
    while IFS= read -r line; do
        value=${line#*: \"}
        value=${value%\"*}
        case $line in
            '  "BackendState": "'*) backend=$value ;;
            '  "AuthURL": "'*) auth_url=$value ;;
            '  "CertDomains": ['*) in_domains=yes ;;
            '    "'*)
                if [ "$in_domains" = yes ] && [ -z "$domain" ]; then
                    domain=${line#*\"}
                    domain=${domain%\"*}
                fi
                ;;
            '  ]'*) in_domains=no ;;
        esac
    done <<ANSWER
$answer
ANSWER
}

# ---------------------------------------------------------------------------- the two states

turn_off() {
    state=off login_url='' address='' error=''
    stop
    [ "$forget" = false ] || forget_login
    [ "$wanted_ok" = yes ] || error=wanted
}

begin() {
    state=starting login_url='' address='' error='' waited=0 key_failed=no
    halt up
    if running daemon; then stop_serving; else start_daemon; fi
    joining=yes
}

follow() {
    if ! running daemon; then       # it stopped by itself
        halt daemon
        state=starting login_url='' address=''
        start_daemon
        joining=yes
        return
    fi
    if ended up; then
        code=1
        read -r code <"$RUN/up.done" || :
        halt up
        rm -f "${RUN:?}/key"
        [ "$with_key" = no ] || [ "$code" = 0 ] || key_failed=yes
        with_key=no
    fi
    # Nothing to hurry for once it works: a look every now and then.
    if [ "$state" = active ] && [ "$checked" -lt "$BEAT" ]; then
        checked=$((checked + 1))
        return
    fi
    checked=0
    login_url=''
    look || backend=''
    waited=$((waited + 1))
    # Only once the daemon answers: before, `up` ends at once and a key would be spent for nothing.
    if [ "$joining" = yes ] && [ -n "$backend" ]; then
        joining=no
        connect
        return
    fi
    case $backend in
        Running)
            [ -e "$STATE/known" ] || : >"$STATE/known"
            waited=0 error='' key_failed=no
            if ! is_address "$domain"; then
                [ -z "$serving" ] || stop_serving
                state=https address=''
            elif [ "$serving" = "$domain" ] && serves "$domain"; then
                state=active address=$domain
            elif serve "$domain" && serves "$domain"; then
                serving=$domain
                state=active address=$domain
            else
                stop_serving
                state=starting address='' error=serve
            fi
            ;;
        NeedsMachineAuth)
            [ -e "$STATE/known" ] || : >"$STATE/known"
            state=approval address='' error='' waited=0
            ;;
        *)
            state=starting address=''
            if [ "$backend" = NeedsLogin ] && is_login_url "$auth_url"; then
                state=login login_url=$auth_url waited=0
                # The address comes from Tailscale: it answered, so it is the key that was refused.
                error=''
                [ "$key_failed" = no ] || error=auth_key
            elif [ "$error" = auth_key ]; then
                error='' waited=0
            elif [ "$backend" = NeedsLogin ] || [ "$backend" = Stopped ]; then
                # one that has just ended is looked at first, at the next turn
                [ -e "$RUN/up.pid" ] || connect
            fi
            [ "$waited" -lt "$PATIENCE" ] || error=${error:-no_answer}
            ;;
    esac
}

# --------------------------------------------------------------------------------- the loop

leave() {
    trap - TERM INT
    drop_key
    halt up
    halt daemon
    rm -f "${DIR:?}/status.json" "${DIR:?}/.status.tmp"
    exit 0
}
trap leave TERM INT

mkdir -p "$DIR" "$STATE" "$RUN"
rm -f "${RUN:?}/daemon.pid" "${RUN:?}/daemon.done" "${RUN:?}/up.pid" "${RUN:?}/up.done" "${RUN:?}/key"
applied='' said='' logged='' silent=0 checked=0 serving='' with_key=no joining=no

while :; do
    read_wanted
    if [ "$change" != "$applied" ]; then
        if [ "$on" = true ]; then begin; else turn_off; fi
        applied=$change
    elif [ "$on" = true ]; then
        follow
    fi
    say
    sleep "$TICK" &
    wait $!
done
