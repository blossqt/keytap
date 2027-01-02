# Third-party software in Keytap

| Component | Licence | Use |
|-----------|---------|-----|
| Qt 6 / PySide6 | LGPL-3.0 | windows, the tray icon, drawing |
| Bitwarden CLI (bw-oss build) | GPL-3.0 | reading your Bitwarden vault |
| comtypes | MIT | UI Automation, for spotting login boxes |
| [Playwright for Python](https://github.com/microsoft/playwright-python) | Apache-2.0 | controlling a dedicated local Edge profile |
| [Segno](https://github.com/heuer/segno) | BSD-3-Clause | generating phone pairing codes locally |
| [Public Suffix List](https://publicsuffix.org/) | MPL-2.0 | telling which addresses are one website |
| [Simple Icons 13.21.0](https://github.com/simple-icons/simple-icons/tree/13.21.0) | [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/) | selected SVG paths in `ui/site_marks.py` for offline website icons |

The site marks identify saved websites. Trademarks belong to their respective owners.

The Public Suffix List is in `public_suffix_list.dat`, in its source form, with
its licence header: the list's rules unchanged, without the comments on each
entry. The licence is at https://mozilla.org/MPL/2.0/.

The Bitwarden CLI is not linked into Keytap: it is Bitwarden's own program in
`tools\bw\bw.exe`, run as a command. It is the open-source build, which has no
Bitwarden-licensed code in it, downloaded unchanged from
https://github.com/bitwarden/clients/releases (the `cli-v…` releases). Its
source is in the same repository, under `apps/cli`.

Keytap is not made by or affiliated with Bitwarden, Inc. Bitwarden is a
trademark of Bitwarden, Inc.
