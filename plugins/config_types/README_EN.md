# Config Types Probe

Test plugin. Registers every host config type and shows the stored values in a sidebar. Not for production.

| Item | Value |
| --- | --- |
| ID | `com.ezco.config_types` |
| Version | `1.0.0` |
| Kind | Sidebar |
| ZIP | `dist-sample-plugins/config_types-1.0.0.zip` |
| Entry | `plugin:ConfigTypesPlugin` |
| LICENSE | Root `LICENSE.md` |

Types: `bool` / `string` / `int` / `float` / `int_range` / `float_range` / `path` / `password` / `color` / `date` / `datetime` / `choice` / `font` / `map`. `date` and `datetime` store Unix seconds (number). `color` stores `#RRGGBB`. `password` uses DPAPI. `int_range` is an example of `sync=True` without `reload`. A `hidden` string and `map` stay out of the config dialog and still show stored values in the sidebar. `map` is included when hidden data is cleared.

## Usage

1. Put `config_types.zip`, or this folder, directly under the data folder `plugins/`
2. Start EzCo (restart if it was already running)
3. Enable this plugin in Plugin Settings
4. Open Settings on the row and try each control
5. After OK / Apply, check that the Config types sidebar matches the Stored line

Turn the plugin off when you are done.

## Development

Source is `plugins/config_types/`. Place that folder under the data `plugins/` directory to load it unpacked. Packaged ZIP is in `dist-sample-plugins/`.
