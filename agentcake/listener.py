"""The listening socket of each of AgentCake's listeners: server.py's local and public ones and dashboard_server.py's.
It binds a port as AgentCake needs (one AgentCake to a port, IPv4 too on IPv6's [::], no reverse lookup of the address),
and closing it does not wait for the requests still being answered. The requests are answered by server.py's handlers;
listener_cap.py bounds the connections of the listeners that face the internet.

    Listener(address, handler, bind_and_activate=True)    http.server's ThreadingHTTPServer, bound as above
"""
import contextlib
import os
import socket
import socketserver
from http.server import ThreadingHTTPServer


class Listener(ThreadingHTTPServer):
    """A listener whose close does not wait for the requests still being answered: their threads are daemon threads
    (ThreadingHTTPServer), so a client that keeps an idle connection open cannot hold serve() up when it stops.
    An IPv6 address (public_listen [::]:8080) gets an IPv6 socket. [::], all of this computer's addresses, takes IPv4
    too, as 0.0.0.0 takes all of IPv4's: the socket turns IPV6_V6ONLY off, as Python's http.server does on [::]
    (DualStackServer), Node.js's server.listen() by default (ipv6Only false) and Go's net.Listen("tcp", "[::]:8080").
    Left alone, each system would decide: Windows takes IPv6 alone by default, Linux as net.ipv6.bindv6only says.
    nginx's listen [::] takes IPv6 alone and wants a second listen line for IPv4, which one setting cannot give. A
    system without dual stack takes IPv6 alone there."""
    block_on_close = False

    def __init__(self, address, handler, bind_and_activate=True):
        if ":" in address[0]:  # an IPv6 address; no IPv4 address or host name has a colon
            self.address_family = socket.AF_INET6
        super().__init__(address, handler, bind_and_activate)

    def server_bind(self):
        """http.server sets SO_REUSEADDR, so that a restart may take the port while the last run's closed connections
        wait out TIME_WAIT. On Windows that option also lets a second socket take a port another one listens on, and two
        AgentCakes would both run on it. There the listener binds without options, as Go's net package and libuv do:
        Windows then refuses a second listener on the address and still lets a restart take the port. Its documentation
        ("Using SO_REUSEADDR and SO_EXCLUSIVEADDRUSE", learn.microsoft.com) shows that a second socket fares the same
        against a listener on one address with no option as with SO_EXCLUSIVEADDRUSE. That option would also count
        connections in TIME_WAIT (libuv, src/win/tcp.c), so a restart soon after a request would be refused.
        It binds as socketserver does, without http.server's naming of the server by socket.getfqdn(host), a reverse
        lookup of the address: on GitHub's macOS machines that of 127.0.0.1 took 35 s, the first time in each process,
        and serve answered nothing meanwhile. The name is CGI's SERVER_NAME only, which AgentCake has no use for: the
        address names it."""
        if os.name == "nt":
            self.allow_reuse_address = False
        if self.address_family == socket.AF_INET6:  # [::] takes IPv4 too (see the class); another address is its own
            with contextlib.suppress(OSError):  # a system without dual stack: IPv6 alone
                self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[0], self.server_address[1]  # IPv6 has two more
