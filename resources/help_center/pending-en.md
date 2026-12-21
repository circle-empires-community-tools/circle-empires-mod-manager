# SDK adapter coverage

Framework API v1, Online public synchronized commands and Replay extensions shipped with their corresponding releases. Two adapters have specific limitations.

- `ISelectionService.Current` reads local selection. `Selection.TrySet` currently returns `local-selection-adapter-unavailable`. Replay uses its own selection markers to show recorded units.
- `UserViewingIntentEvent` covers the existing native camera keys, middle mouse button, edge scrolling, mouse wheel and selection inputs. Minimap click handling remains pending. The game build 1.280 test scenario had no active native minimap control to exercise.

Targeted multiplayer and spectating checks used two isolated clients on the same host. Remote connections, eight-player matches, UU/Radmin and public service bandwidth need separate verification. [Framework public contract](sdk/contracts/framework.md)
