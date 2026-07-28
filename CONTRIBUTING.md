# Contributing to IntelliAttend

Thank you for contributing to IntelliAttend! This guide covers the workflow for all repositories.

## Branch Workflow

1. Create a branch from `school-dev`:
   ```bash
   git checkout school-dev
   git pull origin school-dev
   git checkout -b feat/your-feature
   ```

2. Make your changes and commit:
   ```bash
   git add .
   git commit -m "feat(scope): description"
   ```

3. Push and create a PR to `school-main`:
   ```bash
   git push origin feat/your-feature
   ```

## Commit Messages

We use Conventional Commits:

```
type(scope): description

[optional body]
```

**Types:** `feat`, `fix`, `chore`, `docs`, `refactor`, `test`, `ci`

**Scopes:** `server`, `admin`, `smartboard`, `faculty`, `student`, `web`

**Examples:**
- `feat(server): add WebSocket heartbeat`
- `fix(admin): correct role-based routing`
- `chore(deps): update Flutter SDK`

## Pull Request Requirements

Before submitting a PR:

1. **Code passes linting** — `npm run lint` or `dart analyze`
2. **Code is formatted** — `npm run format` or `dart format .`
3. **Tests pass** — `npm test` or `flutter test`
4. **No secrets** — No API keys, credentials, or `.env` files
5. **Build succeeds** — `npm run build` or `flutter build`

## PR Template

```markdown
## Description
Brief description of changes.

## Type
- [ ] Bug fix
- [ ] New feature
- [ ] Refactor
- [ ] Documentation
- [ ] Other

## Testing
- [ ] Tests pass locally
- [ ] Manual testing performed

## Checklist
- [ ] Code follows project conventions
- [ ] Self-reviewed the code
- [ ] No secrets or credentials committed
- [ ] Documentation updated (if applicable)
```

## Code Style

### Python (Server)
- ruff + black, line-length=100
- Pre-commit hooks enforce formatting

### TypeScript (Admin/Web)
- ESLint flat config
- Prettier for formatting

### Dart (Flutter repos)
- `dart format .` for formatting
- `dart analyze` for static analysis

## Getting Help

- Read the CLAUDE.md in each repo for architecture details
- Check the API contracts in documentation
- Ask in the team channel
