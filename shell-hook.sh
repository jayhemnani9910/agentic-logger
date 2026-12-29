# Optional: saves the exit code, folder and duration of each command, which shell history does not record.
# Add to ~/.bashrc (bash 5 or newer) or ~/.zshrc, then open a new terminal:
#   source /path/to/agentic-logger/shell-hook.sh
# Commands go to a private file that ./capture.sh reads and removes. Nothing is written while capture is
# off or paused, or for commands that start with a space.

if [[ $- == *i* && -z ${__agl_dir-} ]]; then
    __agl_dir="$HOME/.local/share/agentic_logger"

    # Whether capture runs and is not paused; tells it that this shell, $1, has the hook, so it leaves the
    # history alone. Also called when there is nothing to save: history may hold what must not be saved
    __agl_on() {
        local capture started stat n IFS=$' \t\n'
        # The file holds the process id of the capture, which may have been killed without removing it, and when it
        # started, because another program may have that id by now
        read -r capture started < "$__agl_dir/shell/on" && kill -0 "$capture" && [[ ! -e $__agl_dir/paused ]] || return
        if [[ -n $started ]]; then
            read -r stat < "/proc/$capture/stat"
            stat=${stat##*) }
            # One by one: zsh needs a third of a second for all of them in one pattern
            for ((n = 0; n < 19; n++)); do stat=${stat#* }; done
            [[ ${stat%% *} == "$started" ]] || return
        fi
        : >| "$__agl_dir/shell/$1.hook"
    } 2> /dev/null

    # $1 shell, $2 start and $3 end in microseconds, $4 exit code, $5 folder, $6 command
    __agl_write() {
        # With noclobber, zsh refuses to append to a file that is not there yet
        [[ -n ${ZSH_VERSION-} ]] && setopt localoptions clobber
        __agl_on "$1" || return 0
        # The capture process made the folder private; one file per shell, so writes never mix
        printf '%s\0' "$1" "${2:0:13}" "$((${3:0:13} - ${2:0:13}))" "$4" "$5" "$6" >> "$__agl_dir/shell/$1-$$.commands"
    } 2> /dev/null

    if [[ -n ${ZSH_VERSION-} ]]; then
        zmodload zsh/datetime
        __agl_on zsh || :
        autoload -Uz add-zsh-hook
        typeset -g __agl_command= __agl_start= __agl_pwd=$PWD
        # Each function starts with zsh's own options, whatever the user has set
        __agl_preexec() {
            emulate -L zsh
            __agl_command=$1
            __agl_start=${EPOCHREALTIME/[^0-9]/}
            __agl_on zsh || :
        }
        __agl_precmd() {
            local code=$?
            emulate -L zsh
            [[ -n $__agl_command && $__agl_command != ' '* ]] &&
                __agl_write zsh "$__agl_start" "${EPOCHREALTIME/[^0-9]/}" $code "$__agl_pwd" "$__agl_command"
            __agl_command=
            __agl_pwd=$PWD
        }
        # A command still running when the terminal closes; its exit code is not known
        __agl_exit() {
            # Also called when a ( ) or $( ) inside the command calls exit
            [[ $ZSH_SUBSHELL == 0 ]] || return 0
            emulate -L zsh
            __agl_on zsh || :
            [[ -n $__agl_command && $__agl_command != ' '* && $__agl_command != exit ]] &&
                __agl_write zsh "$__agl_start" "${EPOCHREALTIME/[^0-9]/}" '' "$__agl_pwd" "$__agl_command"
            __agl_command=
        }
    elif [[ -n ${EPOCHREALTIME-} ]]; then
        # Bash 5 or newer
        __agl_on bash || :
        __agl_one=1
        __agl_count=0
        __agl_next=1
        __agl_last=
        # $1 exit code of the last command, empty when the terminal closed while it ran
        __agl_save() {
            local - i number seen saved command end=${EPOCHREALTIME/[^0-9]/}
            set +eux
            __agl_on bash
            ((__agl_count)) || return 0
            # One entry for each number since the first of these commands, with a mark in front, as they can have many lines
            number=${__agl_number[__agl_count - 1]}
            saved=$(HISTTIMEFORMAT=$'\1' builtin history $((number - __agl_number[0] + 1)))
            local -a text=()
            while [[ $saved == *$'\1'* ]]; do
                text[number--]=${saved##*$'\1'}
                saved=${saved%$'\1'*}
                saved=${saved%$'\n'*}
            done
            seen=$((__agl_next - 1))
            for ((i = 0; i < __agl_count; i++)); do
                number=${__agl_number[i]}
                command=${text[number]-}
                # The same number means history left it out, as with a space in front. With erasedups an old entry may
                # have gone for the new one; then the text differs
                if [[ $number != "$seen" || $HISTCONTROL == *erasedups* && $command != "$__agl_last" ]] &&
                    [[ -n $command && $command != ' '* ]]; then
                    if ((i + 1 < __agl_count)); then
                        __agl_write bash "${__agl_start[i]}" "${__agl_start[i + 1]}" "${__agl_code[i + 1]}" "${__agl_pwd[i]}" "$command"
                    elif [[ $1$command != exit ]]; then
                        __agl_write bash "${__agl_start[i]}" "$end" "$1" "${__agl_pwd[i]}" "$command"
                    fi
                fi
                seen=$number
                __agl_last=$command
            done
            __agl_count=0
            __agl_pwd=()
        } 2> /dev/null
        __agl_precmd() {
            local code=$?
            __agl_save $code
            return $code
        }
        [[ -n $(trap -p EXIT) ]] || trap '__agl_save ""' EXIT
    fi
fi

# Outside the part above, which runs once, because loading ~/.bashrc or ~/.zshrc again may set these anew
if [[ $- == *i* && -n ${ZSH_VERSION-} ]]; then
    add-zsh-hook preexec __agl_preexec
    add-zsh-hook zshexit __agl_exit
    # First, so the exit code is still the command's own
    typeset -ga precmd_functions
    precmd_functions=(__agl_precmd ${precmd_functions[@]:#__agl_precmd})
elif [[ $- == *i* && -n ${BASH_VERSION-} && -n ${EPOCHREALTIME-} ]]; then
    # PS0 is expanded just before each command runs, also for every line of a pasted block, and prints nothing here. It
    # notes the number of the command in the history, its start, the exit code of the one before, and the folder
    [[ ${PS0-} == *__agl_count* ]] || PS0='${__agl_one:$((__agl_number[__agl_count] = \!, __agl_code[__agl_count] = $?, __agl_start[__agl_count] = ${EPOCHREALTIME/[^0-9]/}, 0))${__agl_one/1*${__agl_pwd[__agl_count]:=$PWD}/}:0}${__agl_one:$((__agl_count++, 0)):0}'"${PS0-}"
    # First, so the exit code is still the command's own; && keeps it, also with set -e. The end is for commands of other
    # terminals that the user's part reads into the history. A shell started from this one may not have the function
    [[ ${PROMPT_COMMAND-} == *__agl_precmd* ]] ||
        PROMPT_COMMAND='${__agl_dir:+__agl_precmd} && :'"${PROMPT_COMMAND:+; $PROMPT_COMMAND}"$'\n__agl_next=$HISTCMD'
fi
