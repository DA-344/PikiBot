"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

# What people see. Custom IDs have everything the listeners need, so buttons never expire.
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

import lavalink
import rcrd

from ..wrapper import AutoPlayMode, Player, QueueMode, ShuffleMode
from .i18n import N_, tr, tr_count
from .icons import icon, progress
from .options import Artwork, GuildOptions, PanelOptions

if TYPE_CHECKING:
    from .polls import Poll
    from .service import Added

type Parts = list[rcrd.MessageComponent]

COMPONENTS_V2 = rcrd.MessageFlags.IS_COMPONENTS_V2
NO_PINGS: dict[str, Any] = {"parse": []}
ERROR_COLOR = 0xD83C3E
COLOR = 0x5865F2
_SOURCE_COLORS = {"youtube": 0xFF0033, "spotify": 0x1ED760, "soundcloud": 0xFF5500}
PRIMARY = rcrd.ButtonStyle.PRIMARY
SECONDARY = rcrd.ButtonStyle.SECONDARY
SUCCESS = rcrd.ButtonStyle.SUCCESS
DANGER = rcrd.ButtonStyle.DANGER
PAGE_SIZE = 10
# The songs to choose from after a search. More would not fit in the screen of a phone.
CHOICES = 6
_LOOPS = {
    QueueMode.NORMAL: N_("Nothing is repeated"),
    QueueMode.LOOP_ALL: N_("🔁 Repeating the queue"),
    QueueMode.LOOP: N_("🔂 Repeating this song"),
}


def cut(text: str, length: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= length else text[: length - 1].rstrip() + "…"


def clock(milliseconds: float) -> str:
    """A duration like ``3:05`` or ``1:02:03``."""
    minutes, seconds = divmod(int(milliseconds / 1000), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes}:{seconds:02}"


def length(track: lavalink.AudioTrack) -> str:
    return tr("live") if track.is_stream else clock(track.duration)


def escape(text: str) -> str:
    """Show a text from outside as it is, without formatting it."""
    return re.sub(r"([\\*_~`|<>\[\]()#:@])", r"\\\1", text)


def link(track: lavalink.AudioTrack, size: int = 80) -> str:
    """The title of a song, with its link if it has one."""
    title = escape(cut(track.title, size)) or tr("Unknown")
    if track.uri and re.fullmatch(r"https?://[^\s()<>]+", track.uri):
        return f"[{title}](<{track.uri}>)"
    return title


def song_label(track: lavalink.AudioTrack) -> str:
    """A song in the suggestions of a command."""
    end = f" · {length(track)}"
    return cut(f"{track.title} — {track.author}", 100 - len(end)) + end


def card(text: str, color: int | None = COLOR) -> Parts:
    return [rcrd.Container([rcrd.TextDisplay(text[:3900])], accent_color=color)]


def button(
    action: str,
    emoji: str | None,
    label: str | None = None,
    *,
    style: rcrd.ButtonStyle = SECONDARY,
    disabled: bool = False,
) -> rcrd.Button:
    return rcrd.Button(
        custom_id=f"mu:{action}", label=label, emoji=emoji, style=style, disabled=disabled
    )


def _bar(player: Player, track: lavalink.AudioTrack) -> str:
    if track.is_stream:
        return tr("🔴 **Live**")
    position = player.position
    line = progress(position / max(track.duration, 1))
    return f"`{clock(position)}` {line} `{clock(track.duration)}`"


def _status(player: Player) -> str:
    queue = player.queue
    parts = [f"🔊 {player.volume}%"]
    if queue.shuffle_mode is ShuffleMode.PERSISTENT:
        parts.append(tr("🔀 Random order"))
    if queue.mode is not QueueMode.NORMAL:
        parts.append(tr(_LOOPS[queue.mode]))
    if player.autoplay_settings.mode is not AutoPlayMode.DISABLED:
        parts.append("♾️ " + tr("Autoplay"))
    return "-# " + " · ".join(parts)


def _options(player: Player, start: int, count: int) -> list[rcrd.SelectOption]:
    tracks = player.queue[start : start + count]
    return [
        rcrd.SelectOption(
            cut(f"{number}. {track.title}", 100),
            # The position could change before somebody chooses it.
            f"{number}:{track.identifier[:80]}",
            description=cut(f"{track.author} · {length(track)}", 100),
        )
        for number, track in enumerate(tracks, start + 1)
    ]


def player_panel(
    player: Player, notice: str | None = None, options: PanelOptions | None = None
) -> Parts:
    """The player that everybody in the channel can use."""
    options = options or PanelOptions()
    track, queue = player.current, player.queue
    body: Parts = []
    if track is None:
        body.append(
            rcrd.TextDisplay(
                tr(
                    "### Nothing is playing\nAdd a song with the button below, or with `/music play`."
                )
            )
        )
    else:
        title = (
            tr("⏸️ Paused in <#{channel}>", channel=player.channel_id)
            if player.paused
            else tr("🎶 Now playing in <#{channel}>", channel=player.channel_id)
        )
        lines = [f"-# {title}", f"### {link(track, 150)}", escape(cut(track.author, 100))]
        if track.extra.get("autoplay"):
            lines.append("-# " + tr("♾️ Chosen by autoplay"))
        elif track.requester and options.requester:
            lines.append("-# " + tr("Added by {user}", user=f"<@{track.requester}>"))
        text = rcrd.TextDisplay("\n".join(line for line in lines if line))
        artwork = track.artwork_url
        if artwork and options.artwork is Artwork.SMALL:
            body.append(rcrd.Section([text], rcrd.Thumbnail(artwork)))
        else:
            body.append(text)
        if artwork and options.artwork is Artwork.LARGE:
            body.append(rcrd.MediaGallery([artwork]))
        if options.bar:
            body.append(rcrd.TextDisplay(_bar(player, track)))
    body.append(rcrd.TextDisplay(_status(player)))
    if notice:
        body.append(rcrd.TextDisplay(notice))

    loop = queue.mode
    shuffled = queue.shuffle_mode is ShuffleMode.PERSISTENT
    empty = track is None
    volume = (
        button("quieter", icon("quieter"), disabled=player.volume <= 0),
        button("louder", icon("louder"), disabled=player.volume >= 200),
    )
    controls: Parts = [
        rcrd.Separator(),
        rcrd.ActionRow(
            [
                button("shuffle", icon("shuffle"), style=SUCCESS if shuffled else SECONDARY),
                button("previous", icon("previous"), disabled=empty and not queue.history),
                button(
                    "pause",
                    icon("play" if player.paused or empty else "pause"),
                    style=PRIMARY,
                    disabled=empty,
                ),
                button("skip", icon("next"), disabled=empty),
                button(
                    "loop",
                    icon("loop_one" if loop is QueueMode.LOOP else "loop"),
                    style=SECONDARY if loop is QueueMode.NORMAL else SUCCESS,
                ),
            ]
        ),
        rcrd.ActionRow(
            [
                *(volume if options.volume else ()),
                button("add", icon("add"), tr("Add")),
                button(
                    "queue:0",
                    icon("queue"),
                    tr("Queue ({n})", n=len(queue)) if queue else tr("Queue"),
                ),
                button("stop", icon("stop"), style=DANGER),
            ]
        ),
    ]
    parts: Parts = [*body, *controls]
    if queue and options.upcoming:
        parts.append(
            rcrd.ActionRow(
                [
                    rcrd.StringSelect(
                        "mu:jump",
                        _options(player, 0, 25),
                        placeholder=tr_count(
                            len(queue),
                            N_("Up next: {n} song. Choose it to play it now"),
                            N_("Up next: {n} songs. Choose one to play it now"),
                        ),
                    )
                ]
            )
        )
    source = track.source_name if track is not None else ""
    color = options.color if options.color is not None else _SOURCE_COLORS.get(source, COLOR)
    return [rcrd.Container(parts, accent_color=color)]


def ended() -> Parts:
    """What is left of the panel after the bot leaves the channel."""
    return card(tr("### ⏹️ The music ended\nStart again with `/music play`."), None)


def added(result: Added) -> Parts:
    """Say what was added to the queue."""
    first = result.tracks[0]
    if result.playlist is not None:
        name = escape(cut(result.playlist, 100))
        text = tr_count(
            len(result.tracks),
            N_("➕ Added **{n} song** from **{playlist}**"),
            N_("➕ Added **{n} songs** from **{playlist}**"),
            playlist=name,
        )
    else:
        text = tr("➕ Added {song}", song=f"{link(first)} · {length(first)}")
    if result.started:
        text += "\n-# " + tr("Playing now")
    else:
        text += "\n-# " + (
            tr(
                "Number {position} in the queue, in about {time}",
                position=result.position,
                time=clock(result.wait),
            )
            if result.wait
            else tr("Number {position} in the queue", position=result.position)
        )
    if result.left_out:
        text += "\n-# " + tr_count(
            result.left_out,
            N_("{n} song did not fit in the queue."),
            N_("{n} songs did not fit in the queue."),
        )
    body: Parts = [rcrd.TextDisplay(text)]
    if first.artwork_url:
        body = [rcrd.Section(body, rcrd.Thumbnail(first.artwork_url))]
    return [rcrd.Container(body, accent_color=_SOURCE_COLORS.get(first.source_name, COLOR))]


def choices(tracks: list[lavalink.AudioTrack], user_id: int, origin: str) -> Parts:
    """The results of a search. ``origin`` is ``play`` for the command, or ``panel``."""
    body: Parts = [rcrd.TextDisplay(tr("### 🔎 Choose a song"))]
    options = []
    for number, track in enumerate(tracks[:CHOICES], 1):
        author = cut(track.author, 60)
        text = rcrd.TextDisplay(
            f"**{number}.** {link(track, 60)}\n{escape(author)} · {length(track)}"
        )
        if track.artwork_url:
            body.append(rcrd.Section([text], rcrd.Thumbnail(track.artwork_url)))
        else:
            body.append(text)
        options.append(
            rcrd.SelectOption(
                cut(f"{number}. {track.title}", 100),
                track.uri or "",
                description=cut(f"{author} · {length(track)}", 100),
            )
        )
    menu = rcrd.StringSelect(f"mu:pick:{user_id}:{origin}", options, placeholder=tr("Add a song…"))
    body.append(rcrd.ActionRow([menu]))
    return [rcrd.Container(body, accent_color=COLOR)]


def queue_page(player: Player, page: int, notice: str | None = None) -> Parts:
    """The whole queue, to look at it and change it."""
    queue, current = player.queue, player.current
    pages = max((len(queue) - 1) // PAGE_SIZE + 1, 1)
    page = min(max(page, 0), pages - 1)
    start = page * PAGE_SIZE

    lines = ["### 📜 " + tr("Queue")]
    if notice:
        lines.append(notice)
    if current is not None:
        lines.append(tr("**Now:** {song}", song=f"{link(current)} · {length(current)}"))
    body: Parts = [rcrd.TextDisplay("\n".join(lines))]
    if queue:
        songs = [
            f"{number}\\. {link(track, 60)} · {length(track)}"
            for number, track in enumerate(queue[start : start + PAGE_SIZE], start + 1)
        ]
        body.append(rcrd.TextDisplay("\n".join(songs)))
        total = queue.total_duration(with_autoplay=False)
        time = f" · {clock(total)}" if total != float("inf") else ""
        where = tr("Page {page} of {pages}", page=page + 1, pages=pages)
        count = tr_count(len(queue), N_("{n} song"), N_("{n} songs"))
        summary = f"-# {where} · {count}{time}"
        body.append(rcrd.TextDisplay(summary))
    else:
        related = queue.autoplay_tracks
        body.append(
            rcrd.TextDisplay(
                tr("Next, from autoplay: {song}", song=link(related[0]))
                if related
                else tr("There are no more songs. Add one with `/music play`.")
            )
        )
    body.append(rcrd.TextDisplay(_status(player)))

    shuffled = queue.shuffle_mode is ShuffleMode.PERSISTENT
    autoplay = player.autoplay_settings.mode is not AutoPlayMode.DISABLED
    loop = queue.mode
    rows: Parts = []
    if queue:
        rows.append(
            rcrd.ActionRow(
                [
                    rcrd.StringSelect(
                        f"mu:remove:{page}",
                        _options(player, start, PAGE_SIZE),
                        placeholder=tr("Remove a song…"),
                    )
                ]
            )
        )
    rows.append(
        rcrd.ActionRow(
            [
                button(
                    f"list:shuffle:{page}",
                    icon("shuffle"),
                    style=SUCCESS if shuffled else SECONDARY,
                ),
                button(
                    f"list:loop:{page}",
                    icon("loop_one" if loop is QueueMode.LOOP else "loop"),
                    style=SECONDARY if loop is QueueMode.NORMAL else SUCCESS,
                ),
                button(
                    f"list:autoplay:{page}",
                    icon("autoplay"),
                    tr("Autoplay"),
                    style=SUCCESS if autoplay else SECONDARY,
                ),
                button(
                    f"list:clear:{page}",
                    icon("clear"),
                    tr("Clear"),
                    style=DANGER,
                    disabled=not queue,
                ),
                button("settings", icon("settings")),
            ]
        )
    )
    if pages > 1:
        rows.append(
            rcrd.ActionRow(
                [
                    button(f"queue:{page - 1}", icon("page_back"), disabled=page == 0),
                    button(f"queue:{page + 1}", icon("page_next"), disabled=page == pages - 1),
                ]
            )
        )
    return [rcrd.Container(body, accent_color=COLOR), *rows]


def loop_text(mode: QueueMode) -> str:
    return tr(_LOOPS[mode])


def poll(poll: Poll) -> Parts:
    """A vote to change the song, or its result."""
    if poll.result is not None:
        votes = tr("{yes} of {needed} votes", yes=poll.yes, needed=poll.needed)
        return card(f"{poll.result}\n-# 🗳️ {votes}", None)
    lines = [
        # Translators: {action} is another text, such as "skip {song}" or "stop the music".
        tr(
            "### 🗳️ {user} wants to {action}",
            user=f"<@{poll.author_id}>",
            action=poll.action.title,
        ),
        tr(
            "**{yes} of {needed} votes** · Ends {when}",
            yes=poll.yes,
            needed=poll.needed,
            when=f"<t:{int(poll.ends_at)}:R>",
        ),
        "-# " + tr("Only the people who are listening can vote."),
    ]
    return [
        *card("\n".join(lines)),
        rcrd.ActionRow(
            [
                button(f"vote:{poll.id}:yes", icon("yes"), tr("Yes ({n})", n=poll.yes), style=SUCCESS),
                button(f"vote:{poll.id}:no", icon("no"), tr("No ({n})", n=poll.no)),
            ]
        ),
    ]


# -- settings

_VOTES = {
    "off": N_("No vote"),
    "50%": N_("Half of the listeners"),
    "66%": N_("Two thirds of the listeners"),
    "100%": N_("Every listener"),
    **dict.fromkeys(("2", "3", "4", "5", "10"), N_("{n} votes")),
}
SHOWS = {
    "bar": N_("Progress bar"),
    "requester": N_("Who added the song"),
    "upcoming": N_("Menu with the next songs"),
    "volume": N_("Volume buttons"),
    "repost": N_("Send it again with every song"),
}
_ARTWORK = {
    Artwork.SMALL: N_("Small artwork"),
    Artwork.LARGE: N_("Large artwork"),
    Artwork.HIDDEN: N_("No artwork"),
}
_COLORS = {
    None: N_("The color of YouTube, Spotify…"),
    0x5865F2: N_("Blurple"),
    0x9B59B6: N_("Purple"),
    0xE0559F: N_("Pink"),
    0xF0474B: N_("Red"),
    0xF2A33A: N_("Orange"),
    0xF7D154: N_("Yellow"),
    0x2DC770: N_("Green"),
    0x1ABC9C: N_("Turquoise"),
    0xFFFFFF: N_("White"),
}


def _menu(name: str, choices: dict[str, str], chosen: str) -> rcrd.ActionRow:
    """A menu with one value, which could have been set to something else in the dashboard."""
    labels = {value: tr(label, n=value) for value, label in choices.items()}
    if chosen not in labels:
        labels = {chosen: tr("Custom: {value}", value=chosen), **labels}
    return rcrd.ActionRow(
        [
            rcrd.StringSelect(
                f"mu:set:{name}",
                [
                    rcrd.SelectOption(label, value, default=value == chosen)
                    for value, label in labels.items()
                ],
            )
        ]
    )


def settings(options: GuildOptions, *, admin: bool) -> Parts:
    """Everything that can be configured."""
    panel = options.panel
    roles = sorted(options.dj_roles)
    colors = {"source" if key is None else str(key): name for key, name in _COLORS.items()}
    return [
        rcrd.Container(
            [
                rcrd.TextDisplay(
                    tr(
                        "## ⚙️ Music settings\n**DJ roles**\nThey change the song without votes, and can edit these settings."
                    )
                    + (
                        ""
                        if admin
                        else "\n-# " + tr("Only people with Manage Server can choose them.")
                    )
                ),
                rcrd.ActionRow(
                    [
                        rcrd.RoleSelect(
                            "mu:dj",
                            placeholder=tr("Choose roles"),
                            min_values=0,
                            max_values=10,
                            disabled=not admin,
                            default_values=[
                                rcrd.SelectDefaultValue(role, "role") for role in roles[:10]
                            ],
                        )
                    ]
                ),
                rcrd.Separator(),
                rcrd.TextDisplay(
                    tr(
                        "**Votes to skip**\nAlso to choose another song of the queue, or to stop the music."
                    )
                ),
                _menu("skip", _VOTES, options.skip_votes),
                rcrd.TextDisplay(tr("**Votes to go back**")),
                _menu("previous", _VOTES, options.previous_votes),
                rcrd.Separator(),
                rcrd.TextDisplay(tr("**What the player shows**")),
                rcrd.ActionRow(
                    [
                        rcrd.StringSelect(
                            "mu:set:shows",
                            [
                                rcrd.SelectOption(tr(label), name, default=getattr(panel, name))
                                for name, label in SHOWS.items()
                            ],
                            placeholder=tr("Only the song"),
                            min_values=0,
                            max_values=len(SHOWS),
                        )
                    ]
                ),
                _menu("artwork", {str(key): name for key, name in _ARTWORK.items()}, panel.artwork),
                _menu("color", colors, "source" if panel.color is None else str(panel.color)),
            ],
            accent_color=COLOR,
        )
    ]
