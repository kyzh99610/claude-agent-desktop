**English** | [中文](docs/CHANGELOG.zh-CN.md)

# What's new

Full notes for each version are on the [releases page](https://github.com/kyzh99610/farsail/releases).

## Next version

**Spending**
- **A cap for one task**: next to the message box, "Spending cap" sets the most the next task may cost. The agent knows its own limit: at half it checks what is left to do, when money runs low it wraps up, and at the cap it stops. Finished files are kept, and one click gives it the same amount again to continue. You can change the cap while it works, and it works for `/goal` too
- Before this, the agent only saw the whole chat's cap, so it could be cut off halfway through a task without knowing
- **You always get the check results**: when the goal budget ran out in the second the checkers came back, the app stopped there and the problems they had found were never shown. Now it tells you first, then stops
- When a long task is compacted midway, the agent is told its spending cap again. The reminder used to be lost with the earlier content

**When a model is busy**
- In a long chat, the app now waits up to 3 minutes for a busy model before switching to the fallback. It used to switch after about 20 seconds without saying so. The fallback then had to read the whole chat again, which cost an extra $1 in one real task
- If it does switch, a notice says which model took over and about how much the switch costs. Your next message goes back to your main model. Short chats still switch right away

**Context size**
- The context number at the top now follows the work. Before, it stayed at its starting value until the task ended, so a new chat showed nothing for the whole task

**Test windows**
- The agent is now told to keep the programs it opens for tests and screenshots out of your way: no window where possible, otherwise one or two at a time, off the screen and without taking the focus. Before, a game test could put five windows in the middle of the screen

**Commands that hang**
- When a command does nothing for 5 minutes (no processor use, no reading or writing), a bar says so. You can stop just that step or keep waiting. If you are away, the step stops by itself after 10 minutes and the agent carries on with what the command had already done. It used to wait for the command's full time limit
- A command that runs longer than 20 seconds shows how long it has been running

**Pictures**
- Pictures the agent made appear right in the list of finished files. Click one to enlarge it
- Folders too big for automatic snapshots list their finished files too. Before, the list stayed empty there, and the `/goal` check was told that no files had changed

**Fixes**
- Reading or editing `../README.md` in your own project is no longer blocked as the app's own file
- Documentation servers get a second try before the chat goes on without them. On a busy PC all three were often skipped although the network was fine
- When a notice bar appears, the chat stays at the newest message

## 1.4.2

- **Sharp taskbar icon**: the window's icon on the taskbar was a small one stretched to twice its size, so it looked blurry. It is now shown at the exact size for your screen scaling, from 100% to 300%
- While it works in the background, the time and cost in the window title change once a minute instead of every second. The status line in the window still counts every second

## 1.4.1

- **A tidier folder**: only `setup.bat` (install) and `gui.bat` (open the app) stay at the top. Command-line chat, batch processing and the environment check moved into `cli`, and the self-test into `dev`. If you made shortcuts to them, make them again
- **Updates leave your batch instructions alone**: every update used to put the built-in text back into `batch/prompt.txt`. From this version on, updates don't touch the `batch` folder
- The first time you use batch processing, it creates the folder with example instructions in your language and opens it for your files. That first run costs nothing
- Command-line windows show the new name too

## 1.4.0

**The app is now called Farsail**
- Claude Helper is now Farsail (远航 in Chinese). The old name was easy to mistake for Anthropic's own Claude desktop app
- Automatic updates keep working, and your settings, chats and spending record stay as they are. The desktop icon gets the new name the first time you open this version
- New icon: a sailboat

**See what it is doing**
- Before it acts, the agent often writes a sentence about what it found and what comes next. That now shows as text and stays visible when the steps are folded. It used to be folded away under a second "Thought for a few seconds", as if it had thought about the same thing twice

## 1.3.7

**Limits no longer end a task**
- At your daily cap, the task pauses and continues after midnight. The queue is kept; it used to be dropped. Raise the cap in Settings and it continues within seconds
- At a Console spend limit, the app says when it resets, links to the page where you can raise it, and continues by itself if that is within a day

**Fewer wasted steps**
- The agent can read long command output that was saved to a file. The app's own security rule used to block that
- Code that contains a function called `shutdown` is no longer blocked as a shutdown command
- A command may run for up to 30 minutes instead of 10, so long tests and recordings aren't cut off
- When a documentation server can't be reached, your first message no longer waits up to 30 seconds

**Small windows**
- The goal bar takes two rows instead of three, the chat title is readable while the agent works, and a new chat opens at the top

## 1.3.6

**Long tasks survive trouble**
- After a freeze, power loss or forced shutdown, the app asks whether to continue the next time you open it. The goal, its budget, what it had spent and the queue are kept
- When the network drops or Anthropic's servers are busy, the task pauses and continues by itself once the connection is back. It used to end there, even in the middle of the night. You can turn this off in Settings → More settings
- Snapshots damaged by a power cut repair themselves. Before, automatic snapshots and Undo could stop working without a word
- A connection that went dead (the PC slept, Wi-Fi or VPN changed) is noticed after 3 minutes instead of 15
- Settings, preferences and the spending record are written so that a power cut can't leave them half-saved

**New in Settings → More settings**
- How much disk space snapshots use, a button to clean up old ones, and a size limit so large videos aren't stored again after every change
- Copy diagnostic info for a bug report, with keys, paths and your user name removed

**Also**
- Big projects open faster: the window no longer waits for the folder to be scanned
- A network problem on your side is no longer called a server error
- If the app isn't running, its window says how to start it again instead of "reconnecting" forever
- `setup.bat` offers to install Python and Git when they're missing

## 1.3.5
- Reopened chats keep their goal, costs, finished files and Undo
- Read other chats while a task is running
- Press Esc twice to stop a task that has run for over a minute

## 1.3.4
- Yellow notices (budget used up, cap reached, answer cut off) are visible again
- A rejected API key is reported right away instead of after 10 retries
- Desktop notifications say whether the task finished, stopped or needs an answer

## 1.3.3
- "Allow all" no longer shows approval cards for commands with `#requires` lines
- `/goal`, `/audit` and `/plan` work with attached files

## 1.3.2
- Menus no longer open partly outside the window

## 1.3.1
- Models can be set to "Latest", which follows new versions by itself

## 1.3.0
- Opus 5.6 and Sonnet 5.6
- Tell the agent something while it works (Ctrl+Enter)
- Optional longer prompt cache: about 2, 4 or 8 hours

## 1.2.0
- Signed automatic updates

## 1.1.0
- Security release: more than 30 fixes; the sandbox can't read browser and chat-app sign-ins

## 1.0.0
- First public version
