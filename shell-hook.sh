# Optional: saves the exit code, folder and duration of each command, which shell history does not record.
# Add to ~/.bashrc (bash 5 or newer) or ~/.zshrc, then open a new terminal:
#   source /path/to/agentic-logger/shell-hook.sh
# Commands go to a private file that ./capture.sh reads and removes. Nothing is written while capture is
# off or paused, or for commands that start with a space.

if [[ $- == *i* && -z ${__agl_dir-} ]]; then
    __agl_dir="$HOME/.local/share/agentic_logger"
    __agl_pwd=$PWD

    # Whether capture runs and is not paused; tells it that this shell, $1, has the hook, so it leaves the
    # history alone. Also called when there is nothing to save: history may hold what must not be saved
    __agl_on() {
        local capture started stat n
        # The file holds the process id of the capture, which may have been killed without removing it, and when it
        # started, because another program may have that id by now
        read -r capture started < "$__agl_dir/shell/on" && kill -0 "$capture" && [[ ! -e $__agl_dir/paused ]] || return
        if [[ -n $started ]]; then
            read -r stat < "/proc/$capture/stat"
            stat=${stat##*) }
            # One by one: zsh needs a third of a second for all of them in one pattern
            for n in {1..19}; do stat=${stat#* }; done
            [[ ${stat%% *} == "$started" ]] || return
        fi
        : >| "$__agl_dir/shell/$1.hook"
    } 2> /dev/null

    # $1 shell, $2 start in ms, $3 exit code, $4 command
    __agl_write() {
        local now=${EPOCHREALTIME/[^0-9]/}
        # With noclobber, zsh refuses to append to a file that is not there yet
        [[ -n ${ZSH_VERSION-} ]] && setopt localoptions clobber
        __agl_on "$1" || return 0
        # The capture process made the folder private; one file per shell, so writes never mix
        printf '%s\0' "$1" "$2" "$((${now:0:13} - $2))" "$3" "$__agl_pwd" "$4" >> "$__agl_dir/shell/$1-$$.commands"
    } 2> /dev/null

    if [[ -n ${ZSH_VERSION-} ]]; then
        zmodload zsh/datetime
        __agl_on zsh
        autoload -Uz add-zsh-hook
        __agl_preexec() {
            __agl_command=$1
            __agl_start=${EPOCHREALTIME/[^0-9]/}
            __agl_on zsh
            return 0
        }
        __agl_precmd() {
            local code=$?
            [[ -n ${__agl_command-} && $__agl_command != ' '* ]] && __agl_write zsh "${__agl_start:0:13}" $code "$__agl_command"
            __agl_command=
            __agl_pwd=$PWD
            return $code
        }
        # A command still running when the terminal closes; its exit code is not known
        __agl_exit() {
            # Also called when a ( ) or $( ) inside the command calls exit
            [[ $ZSH_SUBSHELL == 0 ]] || return 0
            __agl_on zsh
            [[ -n ${__agl_command-} && $__agl_command != ' '* && $__agl_command != exit ]] && __agl_write zsh "${__agl_start:0:13}" '' "$__agl_command"
            __agl_command=
        }
        add-zsh-hook preexec __agl_preexec
        add-zsh-hook zshexit __agl_exit
        # First, so the exit code is still the command's own
        precmd_functions=(__agl_precmd ${precmd_functions:#__agl_precmd})
    elif [[ -n ${EPOCHREALTIME-} ]]; then
        # Bash 5 or newer. PS0 is expanded just before a command runs; this sets the start time and prints nothing
        __agl_on bash
        __agl_start=0
        __agl_last=
        PS0='${__agl_pwd:$((__agl_start = ${EPOCHREALTIME/[^0-9]/}, 0)):0}'"${PS0-}"
        # $1 exit code, empty when the terminal closed while the command ran
        __agl_save() {
            local entry command
            __agl_on bash
            entry=$(HISTTIMEFORMAT='' builtin history 1)
            [[ $entry =~ ^[[:space:]]*[0-9]+[*[:space:]][[:space:]](.*)$ ]] && command=${BASH_REMATCH[1]} || command=
            # The same number and text mean nothing was added: an empty line, or a command history leaves out
            if [[ $__agl_start != 0 && $entry != "$__agl_last" && $command != ' '* && $1$command != exit ]]; then
                __agl_write bash "${__agl_start:0:13}" "$1" "$command"
            fi
            __agl_last=$entry
            __agl_start=0
            __agl_pwd=$PWD
        }
        __agl_precmd() {
            local code=$?
            __agl_save $code
            return $code
        }
        [[ -n $(trap -p EXIT) ]] || trap '__agl_save ""' EXIT
        PROMPT_COMMAND="__agl_precmd${PROMPT_COMMAND:+; $PROMPT_COMMAND}"
    fi
fi
