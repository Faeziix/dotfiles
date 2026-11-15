# vim: ft=zsh
# gregg-hints: like you-should-use, but for the espanso Gregg briefs.
# When a command contains a word you typed out in full and a brief exists for
# it, print: Found brief for "government". You should use: "gv"
#
# espanso also works in the terminal, so a typed `gv ` turns into "government"
# before you press Enter. To avoid nagging about briefs you did use, words that
# espanso expanded, that were pasted, completed or recalled from history are
# excused; only words typed letter by letter get a hint.
#
# Settings:  GREGG_HINTS_FILE     brief file (default: espanso's gregg.yml)
#            GREGG_HINTS_DISABLE  set to 1 to turn hints off
# The brief file is re-read automatically when it changes.

[[ -o interactive ]] || return 0
# Load once, at startup, before zsh-vi-mode wraps the line hooks on the first
# prompt. Hooking in later makes vi-mode's wrapper and zsh's hook dispatcher
# call each other forever, so a second `source` is a no-op. Use `exec zsh`.
(( ${+_gh_loaded} )) && return 0
typeset -g _gh_loaded=1

zmodload -F zsh/stat b:zstat 2>/dev/null || return 0
autoload -Uz add-zle-hook-widget add-zsh-hook

typeset -g GREGG_HINTS_FILE=${GREGG_HINTS_FILE:-$HOME/.config/espanso/match/gregg.yml}
typeset -gA _gh_code       # word or phrase -> code
typeset -gA _gh_word       # code -> word or phrase
typeset -gA _gh_excuse     # word or phrase -> times excused on this line
typeset -g  _gh_mtime='' _gh_prev=''

# Read trigger/replace pairs from the espanso match file, if it changed.
_gh_load() {
    emulate -L zsh -o extendedglob
    local -a st
    zstat -A st +mtime -- $GREGG_HINTS_FILE 2>/dev/null || return 1
    [[ $st[1] == $_gh_mtime ]] && return 0
    _gh_mtime=$st[1]
    _gh_code=() _gh_word=()
    local line trig='' val
    while IFS= read -r line; do
        if [[ $line == (#b)'- trigger: '(*) ]]; then
            trig=${(L)${(Q)match[1]}}
        elif [[ -n $trig && $line == (#b)'  replace: '(*) ]]; then
            val=${(L)${(Q)match[1]}}
            _gh_code[$val]=$trig
            _gh_word[$trig]=$val
            trig=''
        fi
    done < $GREGG_HINTS_FILE
}

# Split text into lowercase prose words. Tokens that aren't plain words
# (flags, paths, identifiers) become '' so they also break up phrases.
_gh_words() {
    emulate -L zsh -o extendedglob
    local tok
    reply=()
    for tok in ${=1}; do
        tok=${tok##[\"\'\`\(]##}
        tok=${tok%%[\"\'\`\),.\;:\!\?]##}
        if [[ $tok == [A-Za-z]##(\'[A-Za-z]##)# ]]; then
            reply+=(${(L)tok})
        else
            reply+=('')
        fi
    done
}

# Count each brief word/phrase in text. Result in the assoc array `found`.
_gh_count() {
    emulate -L zsh
    local -a reply w
    _gh_words $1
    w=($reply)
    local x i n phrase
    local -A seen
    for x in $w; do
        [[ -n $x ]] && (( seen[\$x]++ ))
    done
    for phrase in ${(k)_gh_code}; do
        if [[ $phrase != *' '* ]]; then
            (( ${+seen[$phrase]} )) && found[$phrase]=$seen[$phrase]
        else
            local -a p=(${=phrase})
            n=${#p}
            for (( i = 1; i + n - 1 <= ${#w}; i++ )); do
                [[ ${(j: :)w[i,i+n-1]} == $phrase ]] && (( found[\$phrase]++ ))
            done
        fi
    done
}

# Excuse every brief word/phrase in a chunk of text that wasn't typed by hand.
_gh_excuse_text() {
    local -A found
    _gh_count $1
    local k
    for k in ${(k)found}; do
        (( _gh_excuse[\$k] += found[\$k] ))
    done
}

_gh_line_init() {
    _gh_excuse=()
    _gh_prev=$LBUFFER
}

# Runs before every redraw: work out what changed since last time.
_gh_pre_redraw() {
    emulate -L zsh -o extendedglob
    local cur=$LBUFFER prev=$_gh_prev
    [[ $cur == $prev ]] && return 0
    _gh_prev=$cur
    if [[ $cur == "$prev"* ]]; then
        local added=${cur:${#prev}}
        if (( ${#added} == 1 )); then
            # A code just finished: espanso is about to expand it.
            if [[ $added == [[:space:]\"\'\`,.\;:\!\?\)] ]]; then
                local last=${(L)${prev##*[^A-Za-z]}}
                local wd=${_gh_word[$last]}
                [[ -n $last && -n $wd ]] && (( _gh_excuse[\$wd]++ ))
            fi
        else
            # Several characters at once: paste, completion or espanso output.
            _gh_excuse_text $added
        fi
    elif [[ $prev != "$cur"* ]]; then
        # Line replaced (history, edit in $EDITOR): nothing in it was typed now.
        _gh_excuse=()
        _gh_excuse_text $BUFFER
    fi
    return 0
}

_gh_preexec() {
    emulate -L zsh
    [[ -n $GREGG_HINTS_DISABLE ]] && return 0
    _gh_load || return 0
    local -A found
    _gh_count $1
    local k line=${(L)1}
    local -a hits
    for k in ${(k)found}; do
        (( found[\$k] > ${_gh_excuse[$k]:-0} )) || continue
        hits+=("${(l:6::0:)${line[(i)${(b)k}]}} $k")   # sort key: first position
    done
    (( $#hits )) || return 0
    # One line, in the order the words appear: government → gv  because → bcs
    local out='' y=${(%):-%F{yellow}} b=${(%):-%B} r=${(%):-%b} n=${(%):-%f}
    for k in ${(n)hits}; do
        k=${k#* }
        out+="${out:+  }$y$k → $b${_gh_code[$k]}$r$n"
    done
    print -u2 -r -- "$out"
}

_gh_load
# zsh-autosuggestions wraps every widget it sees; wrapping these hooks makes
# each redraw call itself until zsh gives up. Tell it to leave them alone.
typeset -ga ZSH_AUTOSUGGEST_IGNORE_WIDGETS
ZSH_AUTOSUGGEST_IGNORE_WIDGETS+=(_gh_line_init _gh_pre_redraw)
add-zle-hook-widget line-init _gh_line_init
add-zle-hook-widget line-pre-redraw _gh_pre_redraw
add-zsh-hook preexec _gh_preexec
