#!/bin/sh
# JDev - corrige a saida analogica do PulseAudio no Void Linux.
#
# Algumas placas (ex.: Realtek ALC662) reportam as saidas analogicas como
# "nada plugado". O PulseAudio entao escolhe a saida digital (IEC958) toda
# vez que sobe, e o perfil analogico forcado na sessao nao persiste.
#
# A correcao tem duas camadas:
# 1. bloco marcado em ~/.config/pulse/default.pa forcando o perfil na
#    subida do PulseAudio (vale em qualquer sessao);
# 2. bloco marcado no ~/.xinitrc reaplicando o perfil com espera, porque
#    no boot o PulseAudio pode subir antes de descobrir a placa e o
#    set-card-profile do default.pa falha em silencio (corrida de boot
#    confirmada em 2026-12-10: kill/restart acertava, boot nao).
set -eu

CARD="${JDEV_AUDIO_CARD:-alsa_card.pci-0000_00_1b.0}"
SINK="${JDEV_AUDIO_SINK:-alsa_output.pci-0000_00_1b.0.analog-stereo}"
PROFILE="${JDEV_AUDIO_PROFILE:-output:analog-stereo}"

PULSE_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/pulse"
DEFAULT_PA="$PULSE_DIR/default.pa"
AUTOSTART_DESKTOP="${XDG_CONFIG_HOME:-$HOME/.config}/autostart/jdev-audio-fix.desktop"
SWAY_CONFIG="${XDG_CONFIG_HOME:-$HOME/.config}/sway/config"
XINITRC="${JDEV_AUDIO_XINITRC:-$HOME/.xinitrc}"
SCRIPT_PATH="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)/$(basename -- "$0")"

# Remove o bloco marcado "# jdev-audio-fix:begin" ... "# jdev-audio-fix:end"
# do arquivo $1, no lugar. Nao faz nada se o arquivo nao existe.
remover_bloco() {
    [ -f "$1" ] || return 0
    grep -q '^# jdev-audio-fix:begin$' "$1" || return 0
    tmp="$(mktemp)"
    awk '
        /^# jdev-audio-fix:begin$/ { dentro = 1; next }
        /^# jdev-audio-fix:end$/   { dentro = 0; next }
        !dentro
    ' "$1" > "$tmp"
    cat "$tmp" > "$1"
    rm -f "$tmp"
}

# Limpa as instalacoes antigas: autostart XDG (que o JDev/JWM nao executa)
# e o bloco no config do Sway (que so roda na sessao Sway).
limpar_legado() {
    if [ -f "$AUTOSTART_DESKTOP" ] && grep -q 'jdev-audio-fix' "$AUTOSTART_DESKTOP"; then
        rm -f "$AUTOSTART_DESKTOP"
        echo "Removido autostart XDG antigo: $AUTOSTART_DESKTOP"
    fi
    if [ -f "$SWAY_CONFIG" ] && grep -q '^# jdev-audio-fix:begin$' "$SWAY_CONFIG"; then
        cp -a "$SWAY_CONFIG" "$SWAY_CONFIG.bak-jdev-audio"
        remover_bloco "$SWAY_CONFIG"
        echo "Removido bloco antigo do Sway: $SWAY_CONFIG (backup em $SWAY_CONFIG.bak-jdev-audio)"
    fi
}

aplicar() {
    # Espera a placa aparecer: no boot, o PulseAudio pode responder antes
    # de descobrir o hardware, e o set-card-profile falha sem a placa.
    # So desiste depois de JDEV_AUDIO_WAIT segundos (padrao 30).
    espera="${JDEV_AUDIO_WAIT:-30}"
    i=0
    while [ "$i" -lt "$espera" ]; do
        if pactl set-card-profile "$CARD" "$PROFILE" 2>/dev/null; then
            pactl set-default-sink "$SINK" 2>/dev/null || true
            if [ "$(pactl get-default-sink 2>/dev/null)" = "$SINK" ]; then
                echo "jdev-audio-fix: sink=$SINK profile=$PROFILE"
                return 0
            fi
        fi
        i=$((i + 1))
        sleep 1
    done
    echo "jdev-audio-fix: nao consegui forcar $SINK apos ${espera}s" >&2
    return 1
}

# Instala no ~/.xinitrc (antes do exec da sessao) a reaplicacao com espera.
instalar_sessao() {
    [ -f "$XINITRC" ] || return 0
    cp -a "$XINITRC" "$XINITRC.bak-jdev-audio"
    remover_bloco "$XINITRC"
    tmp="$(mktemp)"
    awk -v script="$SCRIPT_PATH" '
        !feito && /^exec[[:space:]]/ {
            print "# jdev-audio-fix:begin"
            print "\"" script "\" --apply >/dev/null 2>&1 &"
            print "# jdev-audio-fix:end"
            feito = 1
        }
        { print }
        END {
            if (!feito) {
                print "# jdev-audio-fix:begin"
                print "\"" script "\" --apply >/dev/null 2>&1 &"
                print "# jdev-audio-fix:end"
            }
        }
    ' "$XINITRC" > "$tmp"
    cat "$tmp" > "$XINITRC"
    rm -f "$tmp"
    echo "Reaplicacao na sessao instalada em $XINITRC (backup em $XINITRC.bak-jdev-audio)"
}

instalar() {
    mkdir -p "$PULSE_DIR"

    if [ -f "$DEFAULT_PA" ]; then
        cp -a "$DEFAULT_PA" "$DEFAULT_PA.bak-jdev-audio"
        remover_bloco "$DEFAULT_PA"
    else
        # Sem o include, nenhum modulo carrega e nenhuma placa e detectada.
        printf '.include /etc/pulse/default.pa\n' > "$DEFAULT_PA"
    fi

    cat >> "$DEFAULT_PA" <<EOF
# jdev-audio-fix:begin
set-card-profile $CARD $PROFILE
set-default-sink $SINK
# jdev-audio-fix:end
EOF

    limpar_legado
    instalar_sessao

    echo "JDev Audio Fix instalado em $DEFAULT_PA"
    echo "O perfil analogico e forcado na subida do PulseAudio e reaplicado na sessao."
    aplicar
    echo "Para desinstalar: $0 --uninstall"
}

desinstalar() {
    if [ -f "$DEFAULT_PA" ]; then
        cp -a "$DEFAULT_PA" "$DEFAULT_PA.bak-jdev-audio"
        remover_bloco "$DEFAULT_PA"
        # Se so sobrou o include (ou nada), o arquivo nao serve mais.
        if ! grep -qvE '^[[:space:]]*(#.*)?$|^\.include /etc/pulse/default\.pa$' "$DEFAULT_PA"; then
            rm -f "$DEFAULT_PA"
            echo "Removido $DEFAULT_PA (backup em $DEFAULT_PA.bak-jdev-audio)"
        else
            echo "Bloco removido de $DEFAULT_PA (backup em $DEFAULT_PA.bak-jdev-audio)"
        fi
    fi
    if [ -f "$XINITRC" ] && grep -q '^# jdev-audio-fix:begin$' "$XINITRC"; then
        cp -a "$XINITRC" "$XINITRC.bak-jdev-audio"
        remover_bloco "$XINITRC"
        echo "Bloco removido de $XINITRC (backup em $XINITRC.bak-jdev-audio)"
    fi
    limpar_legado
    echo "Desinstalado. A sessao atual mantem o perfil ate o PulseAudio reiniciar."
}

status() {
    if [ -f "$DEFAULT_PA" ] && grep -q '^# jdev-audio-fix:begin$' "$DEFAULT_PA"; then
        echo "instalado: bloco presente em $DEFAULT_PA"
    else
        echo "nao instalado: sem bloco em $DEFAULT_PA"
    fi
    if [ -f "$XINITRC" ] && grep -q '^# jdev-audio-fix:begin$' "$XINITRC"; then
        echo "sessao: reaplicacao instalada em $XINITRC"
    else
        echo "sessao: sem reaplicacao em $XINITRC"
    fi
    echo "sink padrao atual: $(pactl get-default-sink 2>/dev/null || echo '(pulseaudio nao responde)')"
}

case "${1:-}" in
    --apply) aplicar ;;
    --install) instalar ;;
    --uninstall) desinstalar ;;
    --status) status ;;
    *)
        echo "Uso: $0 --install | --apply | --uninstall | --status"
        exit 1
        ;;
esac
