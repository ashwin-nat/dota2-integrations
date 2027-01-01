# Architecture

Dota 2 posts game state to a local receiver. A rule engine turns state changes into events, and the events play sounds.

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
            state["GameState<br/>StateSnapshot: items, abilities,<br/>hero, map, team; keeps the last one"]
            monitors["Monitors<br/>item, ability, midas, map,<br/>match, hero, periodic, once"]
            ingest -->|"update(data)"| state
            state -->|"run(prev, curr)"| monitors
        end

        bus(["EventBus<br/>interface, sync, key = trigger (event key)"])

        subgraph actions["Actions"]
            sound["SoundExecutor<br/>chattiness filter (the only drop)"]
            soundq(["queue"])
            player["SoundManager<br/>pygame playback"]
            sound --> soundq -->|worker| player
        end

        http -->|put| queue -->|get| ingest
        monitors -->|emit| bus
        bus -->|handler| sound
    end

    dota -->|POST| http
```

## Notes

- **Interfaces.** The queue and the bus belong to neither side. The queue keeps the HTTP handler from touching state. The bus is a synchronous topic router that knows nothing about actions.
- **No I/O in the update.** Sound work goes onto its own queue, drained by a worker, so a state update never waits on audio.
- **Monitors compare two updates.** `GameState` passes each monitor the previous update and the current one; with no previous update (startup, match change) nothing fires. So a starting item or the starting day/night plays nothing.
