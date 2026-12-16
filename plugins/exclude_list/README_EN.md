# Exclude List

For a folder or archive EzCo opened, this plugin drops images that match an exclude rule, or keeps only images that match an include rule. It does not delete files or rewrite archives.

| Item | Value |
| --- | --- |
| ID | `com.ezco.exclude_list` |
| Version | `1.0.0` |
| Kind | Sidebar, settings dialog, file-list filter |
| ZIP | `dist-plugins/exclude_list-1.0.0.zip` |
| Entry | `plugin:ExcludeListPlugin` |
| LICENSE | `LICENSE.md` in this folder |

File match looks only at the folder or file EzCo opened. An archive found inside an opened folder is not a file match. Images inside it are judged on the image side, the same as images directly in the folder. The archive is a file match only when that archive itself was opened.

An image relative path is the path from the opened root. For an archive inside a folder it joins the archive location and the path inside the archive, such as `bonus/book.zip/001.jpg`. When the archive itself is opened, the image full path is the path inside the archive.

Methods are exact, partial, wildcard, and regular expression. Exact, partial, and wildcard ignore case. A wildcard `*` can cross `/`. A regular expression is used as written, and there is no time limit.

Only rules whose file match hits are used. An image that hits any exclude rule is dropped. If any include rule applies, an image that hits none of them is dropped. Exclude wins. An image that is the subject of no rule is kept.

## Usage

1. Place `exclude_list-1.0.0.zip`, or this folder, directly under `plugins/` in the data folder
2. Start EzCo (restart after adding it)
3. Enable this plugin in the plugin settings
4. Add appends a new row only when the image pattern is not empty, and the file pattern is not empty unless the target is All. It does not change the selected row. Edit updates only the selected row and cannot be pressed when no row is selected. Delete is available only when a row is selected. All may leave the file pattern empty
5. From current tab keeps the full path when the target is a full path, uses the file name when the target is the file name, and switches All to an exact file name
6. Extensions → Plugins has an item that opens these settings. Saving reloads the open tabs, starting with the current tab
7. The sidebar lists rows whose file match hits the current file, even when the matching images are excluded. Rows that hit an image in the current file stay at the top. Rows that hit none move to the bottom, and their text is gray. Clear a row's check to reload the open tabs without that row. Turning it on uses the row again. Checks are not saved. While EzCo is running, a row with the same contents stays off. Open exclude settings at the bottom opens the same dialog

Disabling the plugin removes the file-list filter.

## Development

Source lives in `plugins/exclude_list/`. Placing this folder under `plugins/` in the data folder loads it as-is. The distribution ZIP is in `dist-plugins/`.

Host API details are in the user manual [plugin reference](../../resources/UserManual/files/plugin-reference-en.html) and [docs/plugins.md](../../docs/plugins.md).
