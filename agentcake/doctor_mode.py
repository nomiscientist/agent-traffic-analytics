"""`doctor`'s lines on server mode's settings (public_listen), read from the settings alone: they need no connection.

mode_checks(c) -> [(name, verdict, info)], none on this computer alone (doctor.py prints them after this computer's):
- a public listener on Windows, which is no server (INSTALL.md), is a WARN (system_check): there a city database is
  never used and no address is looked up (geoip.server_system), so the line says that server mode runs there without
  support, that visitor locations are off and that a supported server runs Linux;
- a public listener on a computer whose data folder (CAKE_HOME) is inside the user's home folder (paths.inside_home)
  is a WARN in conditional words (listen_check): 0.6.4's guide told the path route's computers to copy the server's
  public_listen, and such a computer listens on that address at its next start. A server installed as the Dockerfile
  and SERVER.md's systemd steps say has its data folder, /var/lib/cake, as its account's home folder, which is not
  inside it, and gets no such line. Of the commands that turn the listener off, the second sets an empty value. No way
  of writing an empty argument gives a Windows program an empty value in both Windows PowerShell 5.1, which drops "",
  and PowerShell 7, which after the stop-parsing token (--%) passes two quote characters: on Windows the command passes
  a space, which config set strips (config.coerce);
- a server with neither path_prefix nor public_url, AgentCake at the root of the site's paths, is a WARN (root_check):
  another computer that copies the server's settings to switch to it (INSTALL.md: site_key and path_prefix, and on the
  subdomain route public_url) has nothing that names the server (site_setup.names_a_server), so it runs on its own
  instead. SERVER.md's path rules put AgentCake under /cake.
"""
from agentcake import geoip, paths
from agentcake.doctor_lines import WARN
from agentcake.site_setup import server_mode
from agentcake.wording import text


def mode_checks(c):
    if not server_mode(c):
        return []
    return system_check() + listen_check(c) + root_check(c)


def system_check():
    if geoip.server_system():
        return []
    return [(text("doctor_mode_server"), WARN, text("doctor_mode_windows_server"))]


def listen_check(c):
    if not paths.inside_home(paths.home()):
        return []
    return [(text("doctor_mode_server"), WARN,
             text("doctor_mode_listen", listen=c["public_listen"], launcher=paths.launcher()))]


def root_check(c):
    if c.get("path_prefix") or c.get("public_url"):
        return []
    return [(text("doctor_mode_path"), WARN, text("doctor_mode_root", launcher=paths.launcher()))]
