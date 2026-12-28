# Contributing to SignOps

Thank you for your interest in contributing to SignOps! This document provides guidelines for contributing to the project.

## Contributor License Agreement (CLA)

All contributions to SignOps require a signed Contributor License Agreement (CLA). Before your pull request can be merged, you must sign the appropriate CLA:

- **Individual CLA**: For individuals contributing on their own behalf
- **Entity CLA**: For contributions made on behalf of a company or organization

The CLA ensures that contributors grant the necessary rights to use, modify, and distribute their contributions while supporting the project's open-core business model. For the complete CLA text, legal details, and signing process, see [docs/CLA.md](docs/CLA.md).

CLA Assistant automatically checks and prompts you to sign the CLA on your first pull request.

## How to Contribute

### Reporting Issues

- Use [GitHub Issues](https://github.com/darrenbell09/signops/issues) to report bugs or request features
- Search existing issues before creating a new one
- Provide clear reproduction steps for bugs
- Include relevant details: OS, Python version, deployment environment

### Submitting Pull Requests

1. Fork the repository and create a branch from `main`
2. Make your changes with clear, descriptive commit messages
3. Add tests for new functionality
4. Ensure all tests pass: `pytest`
5. Update documentation as needed
6. Sign the CLA (if you haven't already)
7. Submit a pull request

### Code Style

- Follow PEP 8 for Python code
- Use type hints where appropriate
- Write clear, self-documenting code
- Add comments only for non-obvious logic

### Testing

- Write tests for all new features and bug fixes
- Ensure the full test suite passes before submitting
- Run tests with: `pytest`
- Check test coverage for critical code paths

## Development Setup

See [README.md](README.md) and [docs/self-hosted-setup.md](docs/self-hosted-setup.md) for instructions on setting up a development environment.

## Support

For questions or help with contributing:

- **GitHub Issues**: Technical questions, bugs, feature requests, community support

Please do not use email or social media for support requests. All support is provided through GitHub.

## License

By contributing to SignOps, you agree that your contributions will be licensed under the [Apache License 2.0](LICENSE).

## Open Source vs. Commercial Features

SignOps is open core software:

- **Open source**: Everything needed for self-hosted deployment by a single organization (licensed under Apache 2.0), including the IT Visual Signature Designer, multi-brand kits, and server-side legal-notice tooling
- **Commercial**: Hosted service, MSP multi-tenant management, advanced governance (domain allowlists, two-person approval, real-time change alerts, SAML SSO), scheduled campaign banners and click analytics, and commercial support tooling (separate private repository)

See [docs/open-core-boundary.md](docs/open-core-boundary.md). Contributions to the open-source core are welcome. Commercial features are not accepting external contributions at this time.

## Project Scope

SignOps is designed for IT-controlled email signatures in organizations of any size:

- Focus: IT control, vendor-agnostic architecture, compliance (legal notices)
- In scope: Self-hosted deployment, directory sync, IT-owned templates (including the Visual Designer), signature delivery and enforcement
- Out of scope: End-user signature designers (employees never design signatures); marketing campaign tools and MSP multi-tenant management (paid commercial side)

When contributing, please keep the project scope in mind. Features outside this scope may be declined or deferred.

## Code of Conduct

Be respectful and professional in all interactions. We're building a tool for IT professionals and expect contributor behavior to match that standard.
