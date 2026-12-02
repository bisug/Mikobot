# Plugins

<p align="center">
  <a href="../README.md"><img alt="Mikobot wordmark" src="assets/wordmark-dark.svg" width="420"></a>
</p>

Back to [README](../README.md).

## Contents

- [How plugins are discovered](#how-plugins-are-discovered)
- [Moderation](#moderation)
- [Chat configuration](#chat-configuration)
- [Members and onboarding](#members-and-onboarding)
- [Fun and media](#fun-and-media)
- [Information and diagnostics](#information-and-diagnostics)
- [Search, AI and translation](#search-ai-and-translation)
- [Reference data](#reference-data)
- [Disabled or feature flagged](#disabled-or-feature-flagged)
- [Writing a plugin](#writing-a-plugin)

## How plugins are discovered

`Mikobot/plugins/__init__.py` globs `*.py` in the plugin directory, drops `__init__.py`, applies
`LOAD` and `NO_LOAD`, and exports the result as `ALL_MODULES`. `Mikobot/__main__.py` imports every
name in that list, so dropping a new file into the directory is enough to register it.

64 modules are shipped. Names below are file names without the `.py` suffix, which is what `LOAD` and
`NO_LOAD` expect. The display name in `/help` comes from each module's `__mod_name__`.

## Moderation

| Module | Display name | Commands |
| --- | --- | --- |
| `admin` | Admin | `admincache`, `adminlist`, `promote`, `demote`, `fullpromote`, `title`, `invitelink`, `pin`, `unpin`, `unpinall`, `adminerror`, `anonadmin`, `permapin`, `antichannelpin`, `cleanlinked` |
| `antinsfw` | Anti-NSFW | `antinsfw` |
| `ban` | Ban | `kick`, `skick`, `dban`, `dkick`, `kickme`, `roar`, `unban` |
| `gban` | Anti-Spam | `antispam`, `gban`, `gbanlist`, `ungban` |
| `flood` | Anti-Flood | `flood`, `setflood`, `setfloodmode`, `setfloodtimer`, `clearflood` |
| `locks` | Locks | `lock`, `unlock`, `locks`, `locktypes`, `lockwarns`, `allowlist`, `rmallowlist`, `rmallowlistall`, per-lock reason/action modes |
| `antiraid` | Antiraid | `antiraid`, `raidtime`, `raidactiontime`, `autoantiraid` |
| `mute` | Mute | `mute`, `dmute`, `smute`, `tmute`, `dtmute`, `unmute` |
| `warns` | Warns | `warn`, `dwarn`, `swarn`, `warns`, `warnings`, `rmwarn`, `resetwarn`, `addwarn`, `nowarn`, `warnlist`, `warnlimit`, `setwarnlimit`, `setwarnmode`, `setwarntime`, `warntime`, `strongwarn` |
| `purge` | Purge | `purge`, `spurge`, `del`, `purgefrom`, `purgeto` |
| `zombies` | Zombies | Removes accounts that left |
| `unbanall` | Unbanall | Lifts every ban in a chat |
| `blacklist` | Blacklist | `addblacklist`, `unblacklist`, `blacklist`, `blacklistmode`, `blocklistmode`, `blocklistdelete`, `silentactions`, `addblocklist`, `blocklist`, `rmblocklist`, `rmblocklistall`, `setblocklistreason`, `resetblocklistreason` |
| `blacklist_stickers` | Stickers Blacklist | `blsticker`, `addblsticker`, `blstickermode` |
| `feds` | Feds | `newfed`, `joinfed`, `leavefed`, `subfed`, `unsubfed`, `fban`, `fbanlist` (CSV/JSON), `unfban`, `importfbans`, `fbroadcast`, `fedinfo`, `frules`, `setfrules`, `clearfrules`, `fedchats`, `renamefed`, `delfed`, `setfedlog`, `unsetfedlog`, `fedpromote`, `feddemote`, `feddemoteme`, `fedreason`, `quietfed`, `fedstat`, `fbanstat` |
| `approve` | Approvals | `approve`, `approved`, `unapprove`, `unapproveall`, `approval` |
| `reports` | Reports | `report`, `@admin`, `reports` |

## Chat configuration

| Module | Display name | Commands |
| --- | --- | --- |
| `chatadmin` | Chat Admin | Anonymous admin actions, silent by default |
| `botadmins` | Bot Admin | `botadmins` |
| `connection` | Connect | `connect`, `reconnect`, `connection`, `disconnect`, `allowconnect`, `helpconnect` |
| `cust_filters` | Filters | `filter`, `filters`, `stop`, `stopall`, `removeallfilters` |
| `disable` | DISABLE | `disable`, `enable`, `disablemodule`, `enablemodule`, `listcmds`, `disableable`, `disabledel`, `disableadmin` |
| `fsub` | F-SUB | Forced subscription enforcement |
| `nekomode` | Nekomode | Anime themed reply markup |
| `rules` | Rules | `rules`, `setrules`, `clearrules`, `resetrules`, `privaterules`, `setrulesbutton`, `resetrulesbutton` |
| `settings_export` | Settings | `export`, `import`, `reset` |
| `log_channel` | LOG-SET | `logchannel`, `setlog`, `unsetlog`, `logcategories`, `log`, `nolog` |
| `extra` | Extra | `logs` and the extra command handler keyboards |
| `parity_misc` | Privacy and cleaning | `privacy`, `setlang`, `cleancommand`, `keepcommand`, `cleancommandtypes`, `cleanmsg`, `keepmsg`, `cleanmsgtypes` |

## Members and onboarding

| Module | Display name | Commands |
| --- | --- | --- |
| `welcome` | Welcome | `setwelcome`, `resetwelcome`, `setgoodbye`, `resetgoodbye`, `cleanservice`, `nocleanservice`, `cleanservicetypes`, `cleanwelcome`, `welcome`, `goodbye`, `welcomemute`, plus help variants |
| `newuserinfo` | none | `/userinfo` for a member profile card |
| `afk` | AFK | `afk` |
| `notes` | Notes | `save`, `get`, `clear`, `notes`, `removeallnotes`, `privatenotes` |
| `users` | Users | `groups` |
| `echo` | Echo | `echo`, `say`, `broadcast` (owner and dev users only) |
| `captcha` | Captcha | `captcha`, `captchamode`, `captchabuttons`, `setcaptchatext`, `resetcaptchatext`, `captchakick`, `captchakicktime`, `captchamutetime`, `captcharules`, `resetcaptcha` |
| `bot2bot` | Bot2Bot | `bot2bot`, `bot2botskipreview` |
| `topics` | Topics | `newtopic`, `renametopic`, `closetopic`, `reopentopic`, `deletetopic`, `actiontopic`, `setactiontopic` (forums only) |
| `whispers` | Whispers | Private whisper delivery over an inline query |

## Fun and media

| Module | Display name | Commands |
| --- | --- | --- |
| `fun` | Fun | `dare`, `truth`, `joke`, `rlg`, `decide`, `flirt`, `toss`, `roll`, `shrug`, `bluetext`, `weebify` |
| `couple` | Couple | Couple lookup |
| `cosplay` | Cosplay | `cosplay` search |
| `sangmata` | Imposter | Character name recognition from photos |
| `stickers` | Stickers | Sticker creation and conversion |
| `telegraph` | Hosting | Uploads media to Telegraph and returns the link |
| `hyperlink` | none | `hyperlink`, `pickwinner` |
| `imagegen` | Image Generation Disabled | Image generation, currently flagged off in the module display name |
| `pkang` | none | `pkang` (sticker pack conversion and stealing) |

## Information and diagnostics

| Module | Display name | Commands |
| --- | --- | --- |
| `ping` | Ping | `ping` |
| `alive` | Alive | Uptime card with `psutil` host statistics |
| `speedtest` | Speedtest | `speedtest` |
| `info` | Info | Chat and user information cards |
| `karma` | Karma | Karma counters stored in PostgreSQL |

## Search, AI and translation

| Module | Display name | Commands |
| --- | --- | --- |
| `search` | Search | DuckDuckGo instant answers and Hacker News search |
| `quotely` | Quotely | Quote generation |
| `reverse` | Reverse | Reverse image search |
| `instadl` | Instadl | Instagram media download |
| `tr` | Translator | `echo` translation |
| `bug` | none | `/bug` report relay to the developer chat |

## Reference data

| Module | Display name | Commands |
| --- | --- | --- |
| `anime` | Anime | Anime search, the module lineage from `lostb053` |
| `genshin` | Genshin | Genshin Impact characters, weapons, and artifact lookups |
| `pokedex` | Pokedex | `pokedex`, backed by [PokeAPI](https://pokeapi.co/) |
| `sports` | Sports | `cricket`, `football`, backed by [TheSportsDB](https://www.thesportsdb.com/) |
| `disasters` | Devs | `addsudo`, `addtiger`, runtime elevation helpers |

## Disabled or feature flagged

| Module | State |
| --- | --- |
| `imagegen` | `__mod_name__` is `Image Generation Disabled`, so it is skipped in the help listing until re-enabled |

The AI and chatbot plugins were removed along with their Gemini configuration. `ai` (`/askai`,
`/palm`), `palmchat` (`Miko <question>`), the per-chat chatbot and the `kuki_chats` table are
gone; `google-genai` is no longer a dependency. Two older stubs were retired earlier:
`chatbot.py.txt`, which called the defunct `api.brainshop.ai` echo service, and
`getreaction.py.txt`, dropped rather than ported because Kurigram reactions have no Bot API
equivalent and Telegram's own client already shows that list.

## Writing a plugin

```python
from pyrogram import Client, filters
from pyrogram.enums import ButtonStyle
from pyrogram.types import Message

from Mikobot.events import on_message

__mod_name__ = "EXAMPLE"
__help__ = "Short description shown in /help."


@on_message(filters.command("example"))
async def example(client: Client, message: Message):
    await message.reply_text(
        "Hello",
        reply_markup=None,
    )
```

Rules to follow:

1. File goes in `Mikobot/plugins/<name>.py`. It is registered automatically.
2. Set `__mod_name__` and `__help__` so the module renders correctly in `/help`.
3. Register handlers through the `Mikobot.events` registry (`@on_message`, `@on_callback`).
4. Give every inline button an explicit `style`: `PRIMARY` for navigation, `SUCCESS` for
   confirming actions, `DANGER` for destructive actions.
5. Store state in `Database/sql`. It is the only database; there is no MongoDB layer.
6. Use the shared `state` httpx client from `Mikobot.state` for outbound HTTP.
7. Add a test in `tests/` if the module fixes a regression.
