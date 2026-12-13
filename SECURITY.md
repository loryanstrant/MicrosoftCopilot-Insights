# Security and private reporting

Microsoft Copilot Insights is a community-maintained **0.x preview**, not a
security-certified product or a supported 1.0 release. Review the
[security assessment](docs/implementation/06-security-assessment.md),
[privacy/data flows](docs/implementation/07-privacy-and-data.md) and
[installation/recovery guide](docs/deploy.md) before connecting a real tenant.

## Report a concern privately

Do not put credentials, user prompts, tenant exports, personal identifiers or real
dashboard screenshots into a public issue or pull request. Contact the maintainer
through an existing private channel to arrange a confidential transfer first.
This project does not promise a monitored security mailbox, response deadline or
Microsoft support coverage. Ordinary non-sensitive defects can use GitHub issues
once the public repository exists. Gitea remains the canonical code repository.

Include the version/source commit, affected route or component, reproduction steps
using fictional data and the potential impact. Do not include a working exploit
against somebody else's tenant. Access, containment and production changes remain
the installation owner's decision.

## Before installation or update

1. Obtain the package and its checksum manifest through a trusted channel. Hashes
   detect changed bytes; they are not a publisher signature.
2. Read the exact image identities, software inventories and vulnerability results
   supplied with that package. A completed scan is not a clean security verdict.
3. Use production configuration, restrict ingress, protect the Docker host/socket,
   require trusted TLS and keep matching encryption keys with protected backups.
4. Review all five roles and the model deployment's data-processing terms. Eligible
   prompts leave the database for analysis; automatic retention and access auditing
   are not implemented.
5. Test a matching backup restore on an isolated copy before changing a live install.
   Same-version reinstall evidence is not proof of cross-version migration support.

Windows/Azure installation and general large-tenant performance remain unverified
for the Docker-first preview. No automated workflow in this document authorises
publication, tenant access, a production deployment or a restart.

Docker installation supplies no HTTPS proxy or certificates. The API backend binds
loopback by default. If a remote/container proxy needs a private host bind, restrict
that port to the proxy only and protect the HTTP transport. Configure trusted HTTPS,
sanitised forwarding headers and the actual `TRUSTED_PROXY_HOPS` chain before sign-in.
Never bypass certificate checks. See [Docker setup](docs/install/02-install-with-docker.md).
