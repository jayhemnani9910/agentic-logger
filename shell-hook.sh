# Optional: saves the exit code, folder and duration of each command, which shell history does not record.
# Add to ~/.bashrc (bash 5 or newer) or ~/.zshrc, then open a new terminal:
#   source /path/to/agentic-logger/shell-hook.sh
# Commands go to a private file that ./capture.sh reads and removes. Nothing is written while capture is
# off or paused, or for commands that start with a space.

if [[ $- == *i* && -z ${__agl_dir-} ]]; then
    __agl_dir="$HOME/.local/share/agentic_logger"
    __agl_pwd=$PWD

    # $1 shell, $2 start in ms, $3 exit code, $4 command
    __agl_write() {
        local now=${EPOCHREALTIME/[^0-9]/}
        [[ -e $__agl_dir/shell/on && ! -e $__agl_dir/paused ]] || return 0
        : > "$__agl_dir/shell/$1.hook"
        # The capture process made the folder private; one file per shell, so writes never mix
        printf '%s\0' "$1" "$2" "$((${now:0:13} - $2))" "$3" "$__agl_pwd" "$4" >> "$__agl_dir/shell/$1-$$.commands"
    } 2> /dev/null

    if [[ -n ${ZSH_VERSION-} ]]; then
        zmodload zsh/datetime
        autoload -Uz add-zsh-hook
        __agl_preexec() {
            __agl_command=$1
            __agl_start=${EPOCHREALTIME/[^0-9]/}
            [[ -e $__agl_dir/shell/on ]] && : > "$__agl_dir/shell/zsh.hook"
            return 0
        }
        __agl_precmd() {
            local code=$?
            [[ -n ${__agl_command-} && $__agl_command != ' '* ]] && __agl_write zsh "${__agl_start:0:13}" $code "$__agl_command"
            __agl_command=
            __agl_pwd=$PWD
            return $code
        }
        add-zsh-hook preexec __agl_preexec
        # First, so the exit code is still the command's own
        precmd_functions=(__agl_precmd ${precmd_functions:#__agl_precmd})
    elif [[ -n ${EPOCHREALTIME-} ]]; then
        # Bash 5 or newer. PS0 is expanded just before a command runs; this sets the start time and prints nothing
        __agl_start=0
        __agl_last=
        PS0='${__agl_pwd:$((__agl_start = ${EPOCHREALTIME/[^0-9]/}, 0)):0}'"${PS0-}"
        __agl_precmd() {
            local code=$? entry number command
            entry=$(HISTTIMEFORMAT='' builtin history 1)
            [[ $entry =~ ^[[:space:]]*([0-9]+)[*[:space:]][[:space:]](.*)$ ]] && number=${BASH_REMATCH[1]} || number=0
            command=${BASH_REMATCH[2]-}
            # The same number means nothing was added: an empty line, or a command history leaves out
            if [[ $__agl_start != 0 && $number != "$__agl_last" && $command != ' '* ]]; then
                __agl_write bash "${__agl_start:0:13}" $code "$command"
            fi
            __agl_last=$number
            __agl_start=0
            __agl_pwd=$PWD
            return $code
        }
        PROMPT_COMMAND="__agl_precmd${PROMPT_COMMAND:+; $PROMPT_COMMAND}"
    fi
fi
