English only

# Owner overlay on the Feishu plugin

This fork is [NousResearch/hermes-official-plugins](https://github.com/NousResearch/hermes-official-plugins)
plus the owner's Feishu patches. Until Hermes v0.23.6 they lived in core
([Adonis0123/hermes-agent](https://github.com/Adonis0123/hermes-agent), its `PATCHES.md` keeps the numbers);
v0.23.6 moved Feishu out of core (`cad3ea20c7`), so the Feishu half of the overlay lives here now.

Branch `adonis` = the plugin commit pinned by the running core's `plugin-catalog/feishu.yaml` (`sha:`)
plus the commits below. At each core upgrade, rebase `adonis` onto the new pinned sha.

| # | Patch | Core half |
|---|-------|-----------|
| 2 | [Quiet Feishu replies, CardKit stream card, plugin send](#2-quiet-feishu-replies-cardkit-stream-card-plugin-send) | none |
| 6 | [Feishu sender display-name overrides](#6-feishu-sender-display-name-overrides) | none |
| 7 | [Optional Feishu stream card header](#7-optional-feishu-stream-card-header) | none |
| 8 | [Feishu card clicks get a toast and a delivered confirmation](#8-feishu-card-clicks-get-a-toast-and-a-delivered-confirmation) | `gateway/run_inbound.py` (`_hm_dispatch_inline_plugin_command`) stays in core |

Plugin-only adaptations made in the move (on top of the sections below):

- `hermes feishu send` is registered from `feishu/register.py` (core's `register()` moved there), and only
  when the context offers `register_cli_command`.
- The card-click toast string `platform.feishu.card_action.received` is in `feishu/_i18n.py`.
- Upstream `feishu/tests/test_plugin_reload.py` fakes `_resolve_sender_profile` with `**_kw`, since patch 2
  passes `chat_id`.

## Tests

From `feishu/`, with a hermes-agent checkout of the running core on `PYTHONPATH` and `lark-oapi` importable:

```bash
PYTHONPATH=<hermes-agent> python -m pytest -q -p no:randomly $(awk '/^tests/ { print ($1 ~ /::/ ? "--deselect=" : "--ignore=") $1 }' ../gate-known-fail.txt)
```

`gate-known-fail.txt` lists the upstream plugin tests that need a newer core than the one pinned here
(the plugin at the pinned sha is tested against hermes-agent `main`). The upgrade gate deselects (a whole file: ignores) exactly
those; drop a line when the core catches up.

## 2. Quiet Feishu replies, CardKit stream card, plugin send

Commits: [`8d72901724`](https://github.com/Adonis0123/hermes-agent/commit/8d7290172494c4b01c5ad064498ec873dc67eb0d), [`e5d2891fc4`](https://github.com/Adonis0123/hermes-agent/commit/e5d2891fc48ff7a9ca668916b20eac1afa1c90bf), [`c3316c1889`](https://github.com/Adonis0123/hermes-agent/commit/c3316c1889911034fd3dbd3956e984d2fd29bbba), [`641e165291`](https://github.com/Adonis0123/hermes-agent/commit/641e1652910c1a1c8d2d177ea69558c9d22d03dd), [`12d21e2bc8`](https://github.com/Adonis0123/hermes-agent/commit/12d21e2bc82fa749d1cde26759b65066d91fa5b8)

**What it does.**

- `@_all` (@everyone) is not treated as a mention of the bot.
- Inside a topic the bot already joined, a follow-up reply continues the session without a new @mention.
- In group chats the first @mention opens a message topic on that message, and replies go there. DMs stay flat.
- Reactions on bot messages are ignored by default. When routing is on, plain acknowledgement emojis (thumbs-up, OK, ...) are still dropped.
- Optional CardKit stream card: one card per turn, kept open across tool rounds (patch 1), reopened
  when CardKit already closed streaming mode, and replaced by a classic message when the card cannot
  be created, so the start of the answer is never lost.
- `hermes feishu send`: a plugin CLI command that always posts a classic message. The returned id is
  a threadable `om_` id, and the text is mirrored into the target session like `hermes send`.
- Feishu keys in `config.yaml` may sit under `platforms.feishu` or `platforms.feishu.extra`.
- Markdown tables in the final stream card are rendered as native CardKit tables.
- Feishu renders a paragraph that follows a list (after a blank line) as part of the list's last item.
  The final stream card therefore also ends its markdown element at the blank line where a list ends
  (the next non-blank line is neither a list item nor indented continuation), and the closed card is
  rebuilt for that split even when it has no table. Fenced code and tables are unchanged.
- A topic follow-up that @-mentions someone other than the bot is not admitted, so the agent does not act on a message meant for a teammate. Sender names come from the chat members API.
- A plain reply inside a topic carries `parent_id == root_id`. The quoted text the agent sees is labelled as the topic root, not as a quote, so the agent answers the latest question in the topic.

**Files.** `feishu/adapter.py`, `feishu/cli.py`,
`feishu/tests/test_feishu_overlay_contracts.py`, `feishu/tests/test_feishu_stream_card.py`,
`feishu/tests/test_feishu_native_tables.py`

**Config keys** (`platforms.feishu.extra.*`, env var in brackets; per-chat override via `group_rules.<chat_id>` where noted):

| Key | Default | Meaning |
|-----|---------|---------|
| `thread_followup_without_mention` (`FEISHU_THREAD_FOLLOWUP_WITHOUT_MENTION`) | `true` | Topic follow-ups need no @mention |
| `auto_thread` (`FEISHU_AUTO_THREAD`) | `true` | First group @mention opens a topic |
| `route_inbound_reactions` (`FEISHU_ROUTE_INBOUND_REACTIONS`) | `false` | Route reactions on bot messages to the agent |
| `stream_card` (`FEISHU_STREAM_CARD`), per-chat | `false` | Stream answers into a CardKit card |
| `stream_card_in_thread` (`FEISHU_STREAM_CARD_IN_THREAD`), per-chat | `false` | Also use the card inside topics |
| `stream_card_title` (`FEISHU_STREAM_CARD_TITLE`), per-chat | `Hermes` | Header title of the stream card |

Card streaming follows the global `streaming.enabled` switch.

**Upstream-able?** Partly.
The quiet-group defaults (`@_all`, topic follow-up, auto-topic) and the chat-members sender lookup
are owner preferences that deliberately contradict six upstream tests in `feishu/tests/test_feishu.py`
(`test_at_all_still_requires_policy_gate`, `test_explicit_thread_id_is_preserved`,
`test_regular_reply_root_id_does_not_become_thread_id`,
`test_sender_name_falls_back_to_union_id_when_tenant_user_id_is_denied`,
`test_sender_name_falls_back_to_open_id_when_every_user_id_tier_fails`,
`test_duplicate_aliases_do_not_cost_extra_lookups`). They are skipped on this fork; each skip
names the overlay contract that covers the same input.
The CardKit card and `hermes feishu send` are generic and could be offered as separate opt-in PRs.

## 6. Feishu sender display-name overrides

Commits: `7c03fb094f`.

**What it does.** `platforms.feishu.extra.sender_name_overrides` maps a sender `open_id` to the
display name used for inbound `SessionSource.user_name` (the `[name] message` prefix the model sees).
On a hit, `_resolve_sender_profile` uses the override and skips the chat member-list lookup; on a
miss it behaves exactly as upstream. Keys and values are stripped; blank entries count as unset.
Outbound @-mentions are untouched.

**Files.** `feishu/adapter.py`, `feishu/tests/test_feishu.py`

**Config keys.** `platforms.feishu.extra.sender_name_overrides` (dict, `open_id` -> name; default empty).

**Upstream-able?** Yes. It is a small, opt-in adapter setting.

## 7. Optional Feishu stream card header

Commits: `466d1532b7`.

**What it does.** `platforms.feishu.extra.stream_card_header` (env `FEISHU_STREAM_CARD_HEADER`,
default `true`) controls the blue title bar on the CardKit stream card. When `false`,
`_build_stream_card_json` leaves `header` out of the schema 2.0 card JSON, so the creating send,
the finalize native-table swap and the table restore before re-streaming all build the card without
it. `group_rules.<chat_id>.stream_card_header` overrides per chat; unset inherits the global value.
With the default the card is identical to upstream plus patch 2.

**Files.** `feishu/adapter.py`, `feishu/tests/test_feishu_stream_card.py`

**Config keys.** `platforms.feishu.extra.stream_card_header` (bool, default `true`; per-chat override
via `group_rules.<chat_id>.stream_card_header`).

**Upstream-able?** Yes. It is a small, opt-in adapter setting.

## 8. Feishu card clicks get a toast and a delivered confirmation

Commits: `6ade334c73`.

**What it does.** A card button click is routed as a synthetic event whose `message_id` is the
callback token (`c-…`, kept for dedup), and the gateway hands that id back as `reply_to`. Feishu's
reply API rejects it (`99992354 not a valid {open_message_id}`), so the confirmation of every click
was lost on the stream card and on the post/text fallback. `_send_raw_message` now replies only to
an `om_` message id; any other `reply_to` is dropped, so the message is posted to the chat (or
anchored on an `om_` `reply_to_message_id` / `thread_id` from the metadata, as before).
`_card_reply_anchor` no longer passes a non-`om_` id through. Replies to `om_` ids are unchanged.

A plugin card takes a moment to settle after a click, and the callback used to answer with nothing.
`_on_card_action_trigger` now answers a click it forwards as a synthetic `/card` command with an
`info` toast, `platform.feishu.card_action.received` ("Got it, working on it…"), seen by the clicker
only. A click that could not be scheduled, and the approval / update-prompt / clarify / picker
buttons, answer as before. `_card_toast` takes the toast type (default `warning`).

Plugin card clicks no longer queue. The synthetic `/card` command went through the chat's guarded
pipeline, so while the chat had an agent turn running, or an earlier click was still in its handler,
the click waited for that turn and the clicker got the "queued for the next turn" ack. Now, when a
plugin registered the click's command, `_dispatch_card_plugin_command` skips the per-chat lock and the
session guard, marks the event `_hermes_plugin_command_inline` and dispatches it inline
(`_dispatch_inline_reply`, as a bypass command). The runner's `_handle_message` honours the mark right
after admission (authorization, `pre_gateway_dispatch`, estop): `_hm_dispatch_inline_plugin_command`
applies the idle path's slash access gate and command hooks, runs the plugin through
`_hm_dispatch_quick_and_plugin_commands` (drain gate and quick commands first, plugin session context included), and returns. It never queues behind,
interrupts or starts an agent turn, even when the handler raised. Concurrent clicks each run.
The handler's non-empty reply is sent to the chat under the reply-anchor rule above. Duplicate tokens
are still dropped. Built-in commands, unregistered commands, typed messages and other platforms keep
the guarded path. When a plugin registered `/card`, clicks route as `/card <tag> <json>` with
`message_id` set to the callback token (non-button Card 2.0 callbacks `select_static`,
`multi_select_static`, `form`, `input` also forward `action.option` / `options` / `form_value` /
`input_value` / `name` as `_option` / `_options` / `_form_value` / `_input_value` / `_name` inside
the JSON payload); without a `/card` plugin they keep upstream's `card_button:<tag>` synthetic TEXT
event with empty `message_id`.

Card clicks and reactions run upstream's `FeishuSyntheticEventsMixin`
(`adapter_synthetic_events.py`), so each must pass `_admit_synthetic` (the text admission gate) before
it is routed; the fast lane starts only after that. Older copies of `_handle_reaction_event`,
`_handle_card_action_event` and `_dispatch_synthetic_event` in `adapter.py` used to shadow the mixin
and skip the gate; they are gone. Their overlay deltas live in the mixin: the `card_click` fast lane,
the sender name from the chat members API (`_resolve_sender_profile(..., chat_id=)`), and patch 2's
reaction gates (`route_inbound_reactions`, silent acknowledgement emojis), which drop a reaction
before admission. `feishu/tests/test_feishu_bot_admission.py` adapts upstream's inputs to these
deltas: its fake sender lookup takes `chat_id`, its reaction helper turns routing on and uses a
non-acknowledgement emoji.

**Files.** `feishu/adapter.py`, `feishu/adapter_synthetic_events.py`,
`feishu/_i18n.py` (all 17 languages),
`feishu/tests/test_feishu_reply_target.py`, `feishu/tests/test_feishu_approval_buttons.py`,
`feishu/tests/test_feishu_bot_admission.py`

**Config keys.** None. The toast text is the locale key above, so a user overlay
`<home>/locales/<lang>.yaml` can reword it.

**Upstream-able?** Yes. The post/text half is an upstream bug and the toast is generic; the stream
card half needs patch 2.

