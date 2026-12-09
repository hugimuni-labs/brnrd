---
title: Your board on your phone
description: Open your own board from your phone through a tunnel you run. Free, with nothing of brnrd.dev in the path.
---

You can open the board of your own computer from your phone, anywhere. Your
computer serves the board. A tunnel tool that you install carries it to your
phone. brnrd.dev is not in the path, and it costs nothing.

There are two kinds of tunnel:

- **A private network (start here).** With [Tailscale](https://tailscale.com),
  only your own devices can see the address.
- **A public tunnel.** With [cloudflared](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/)
  or [ngrok](https://ngrok.com), anyone who knows the address can reach the
  sign-in page.

Both kinds use the same guarded board. Every request needs a sign-in, and you
sign in your phone once every 30 days.

brnrd does not install a tunnel tool for you, and it runs nothing on our
servers for this. You install the tool you choose, and brnrd serves and guards
the board.

## Private network with Tailscale

1. Install Tailscale on this computer and on your phone, and sign in to the
   same account on both.
2. In the Tailscale admin console, turn on MagicDNS and HTTPS certificates
   (DNS page). `tailscale serve` will ask for this if it is off.
3. On this computer, turn reach on with your machine's Tailscale name. You can
   find the name with `tailscale status`, or in the admin console. It looks
   like `mac.tail1234.ts.net`.

   ```bash
   brnrd reach on mac.tail1234.ts.net
   brnrd loom restart
   ```

4. Point Tailscale at the board. The guarded board listens on port 4778 unless
   you chose another with `--port`.

   ```bash
   tailscale serve --bg 4778
   ```

5. Sign in your phone:

   ```bash
   brnrd reach link
   ```

   It shows a QR code and a link. Scan the code with your phone, or send the
   link to yourself, and open it within 10 minutes. Tap **Sign in**.
6. On the phone, add the page to your home screen so it opens like an app.

The address only works on devices in your tailnet. Tailscale makes the HTTPS
certificate on your computer, so Tailscale does not see what you read or send.

## Public tunnel with cloudflared or ngrok

Use this when you cannot install Tailscale on the phone. Pick a fixed name
for the tunnel, because the board answers only on the names you give it.

With a Cloudflare named tunnel on your own domain, or an ngrok static domain:

```bash
brnrd reach on board.example.com
brnrd loom restart
cloudflared tunnel run --url http://127.0.0.1:4778 <your tunnel>
# or: ngrok http --url=board.example.com 4778
brnrd reach link
```

A quick tunnel (`cloudflared tunnel --url http://127.0.0.1:4778`) gets a new
random name each time it starts. To use one, allow the whole family of names
with a leading dot, then make the link for the name it printed:

```bash
brnrd reach on .trycloudflare.com
brnrd reach link --host the-name-it-printed.trycloudflare.com
```

The tunnel company ends the HTTPS connection on its own servers. It can see
what you read and send through it. Choose one you trust with that.

## Who can do what (the threat model)

Read this before you turn reach on.

- **A signed-in phone steers an agent on this computer.** Whoever holds a
  signed-in device can read your threads and send letters. A letter can make
  the resident run commands on this computer with your accounts. Treat a
  signed-in phone like an unlocked laptop.
- **brnrd listens only on this computer.** The guarded board listens on
  127.0.0.1. Only your tunnel tool lets anything else in.
- **Nothing answers without a sign-in.** Without a session, every request gets
  the sign-in page or an error, never the board, on both kinds of tunnel.
- **It answers only on your names.** A request for any other name is refused,
  even with a valid session.
- **A sign-in link works once, for 10 minutes.** Opening the link does not
  sign in; only the button does. So a chat app that opens links to make a
  preview cannot use it. Do not paste a link where other people can see it.
- **Sessions last 30 days.** Then the phone must sign in again.
- **You can sign out every device at once:** `brnrd reach logout`. Do this
  if you lose a phone. It also cancels unused links.
- **Wrong tries are limited.** After 10 wrong links in 10 minutes, further
  wrong links are refused for 10 minutes. A good link from `brnrd reach link`
  always signs in, so someone sending wrong links cannot lock you out.
- **Links and sessions stay on this computer.** brnrd keeps only their hashes,
  in `loom/reach/` in your brnrd home, readable only by you. They are never
  written to your self repository or sent anywhere.
- **HTTPS is required.** The session cookie is marked Secure, so a phone on
  plain `http://` cannot sign in. Both kinds of tunnel above give you HTTPS.
- **Never point a tunnel at the plain local board** (`board_port`, the board at
  `http://127.0.0.1:4777`). That board has no sign-in, because it is only for
  this computer. brnrd refuses requests there that carry a tunnel's
  forwarding headers, but do not rely on that.

On a private network, only your tailnet's devices reach the sign-in page. On a
public tunnel, anyone who learns the address reaches it, and the sign-in is
what stops them.

## Commands

| Command | What it does |
| --- | --- |
| `brnrd reach on <name> [--port N]` | Turns on the guarded board for your tunnel's name. Restart the loom after. |
| `brnrd reach link [--host <name>]` | Prints a one-use sign-in link and its QR code, good for 10 minutes. |
| `brnrd reach logout` | Signs out every device and cancels unused links. |
| `brnrd reach status` | Shows the port, the names and how many devices are signed in. |
| `brnrd reach off` | Turns the guarded board off after the next loom restart. |

The settings live in `loom/config.toml` as `reach_port` and `reach_hosts`.
