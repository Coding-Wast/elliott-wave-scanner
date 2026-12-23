# Security

## Reporting a vulnerability

Please do not describe a security problem in a public issue. Use **"Report a vulnerability"** in the
[Security tab](https://github.com/Coding-Wast/elliott-wave-scanner/security) of this repository, which only the
maintainer can read. If that button is not there, open an issue that only asks for a private way to get in touch,
without any details.

This is a private hobby project: there is no guaranteed response time and no bug bounty. Only the newest version on
`main` gets fixes.

## What to keep in mind when running it

- The dashboard is made for your own computer or your home network. Never forward a port from your router to it.
- Your tokens belong in `.env`, which git ignores. Never paste it into an issue or a log excerpt.
- The tool has no broker or exchange connection and holds no trading keys.
