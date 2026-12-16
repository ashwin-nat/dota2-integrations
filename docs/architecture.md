# Architecture

Dota 2 posts game state to a local receiver. A rule engine turns state changes into events, and the events run actions: sounds and webhooks.

This covers the live flow only (ingress, rule engine, actions). Rule compilation at startup, the editor, sharing, packs and chat translation are not shown.

```mermaid
flowchart LR
    dota["Dota 2 client<br/>GSI, ~1 frame/s"]

    subgraph soundbo["Soundbo"]
        direction LR

        subgraph ingress["Ingress"]
            http["http_server<br/>aiohttp, POST /"]
        end

        queue(["asyncio.Queue<br/>interface"])

        subgraph engine["Rule engine"]
            direction TB
            ingest["ingest task<br/>single writer of state"]
            state["GameState<br/>StateSnapshot: items, abilities,<br/>hero, map; keeps the last one"]
            monitors["Monitors<br/>item, ability, midas, map,<br/>hero, periodic, once"]
            ingest -->|"update(data)"| state
            state -->|"run(prev, curr)"| monitors
        end

        bus(["EventBus<br/>interface, sync, key = rule id"])

        subgraph actions["Actions"]
            sound["SoundExecutor<br/>burst drop, chattiness filter"]
            webhook["WebhookExecutor<br/>per-URL cooldown"]
            soundq(["queue"])
            webhookq(["queue"])
            player["SoundManager<br/>pygame playback"]
            post["HTTP POST<br/>to the webhook URL"]
            sound --> soundq -->|worker| player
            webhook --> webhookq -->|worker| post
        end

        http -->|put| queue -->|get| ingest
        monitors -->|emit| bus
        bus -->|handler| sound
        bus -->|handler| webhook
    end

    dota -->|POST| http
```

## Notes

- **Interfaces.** The queue and the bus belong to neither side. The queue keeps the HTTP handler from touching state. The bus is a synchronous topic router that knows nothing about actions.
- **No I/O in the update.** Sound and webhook work goes onto their own queues, drained by workers, so a state update never waits on audio or network.
- **Monitors compare two updates.** `GameState` passes each monitor the previous update and the current one; with no previous update (startup, match change) nothing fires. So a starting item or the starting day/night plays nothing, for sounds and webhooks alike.
