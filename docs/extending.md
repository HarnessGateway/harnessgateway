# Extending the platform

For whoever builds an edition. The core is the whole platform for one person. An edition changes the audience (an
organization, many organizations) and is an extension: a class named in `HG_EXTENSIONS` as `module:Class`, loaded by
every process. It holds no code of the core and changes none.

```python
from harnessgateway.edition import Extension, Forbidden, On, Principal

class Mine(Extension):
    name, version = "mine", "1.0.0"

    async def authorize(self, who: Principal, action: str, on: On) -> None:
        if action == "providers.delete":
            raise Forbidden("nobody deletes a provider here")
```

`harnessgateway.edition` is everything an extension may import. What is there stays where it is from one version
to the next; anything that is not there may move. Extensions are a chain, asked in the order they were named: a part
is offered once, a question is put to every one and any may refuse, and what one adds never takes the place of
another's or of the core's.

## The seams

| Seam | What an extension does with it |
|---|---|
| `drivers()`, `blob_stores()`, `sealer()` | Supplies a part in place of the core's: where sandboxes run (`HG_DRIVER`), where bytes are kept (`HG_BLOBS=scheme://…`), what seals secrets at rest |
| `migrations()` | Its folder of schema files, applied after the core's and recorded under its name |
| `start(platform)` | Is handed the platform, once the schema is up to date and before anything is served |
| `authenticate(request)` | Says who a request comes from, when it knows; otherwise the core's logins and API keys do |
| `authorize(who, action, on)` | Is asked with every check: what is done, to what, and whose it is. Raising `Forbidden` refuses it |
| `gives_roles` | Says that it gives roles their meaning. With no extension that does, the core serves admins alone |
| `before_turn(who, request)` | May refuse a request before it becomes a turn: a quota, a licence |
| `egress(org_id, policy)` | Narrows what a sandbox may reach. More may be denied; nothing more may be allowed |
| `on_change(conn, change)` | Is told of every change inside the transaction that makes it: an audit row is kept with the change, or neither is |
| `on_event(name, about)` | Is told what happened by itself: `turn.finished`, `egress.connection` |
| `housekeep(platform, elapsed_s)` | Runs once a minute, in one process |
| `routes(api)` | Adds routes. `api.route(path, method, action, handler)` makes one authenticated and authorized as the core's are. A route that takes the place of one that is there is refused |
| `console()` | Its folder of console files, served under `/console/x/<name>/`. Its `edition.js` exports `pages`, `signIns`, `signOut`, and `names` |

## What the core carries for the layers above

- **An organization on every row.** The core makes exactly one. Every transaction on an organization's rows carries
  its id as the setting `hg.org_id`, and can run as a role an edition names (`db.tenant_role`), for row-level policies.
- **An owner on everything someone makes**, and **a caller on every request**: an organization, an identity, the
  API key they came with, and their role.
- **One check.** Every route names its action (`thing.verb`), and `permit` is the one place it is decided.
- **Identities.** Users and service accounts are the core's own rows, with a role each. An edition makes more of
  them, and says what each role allows.
- **Raw usage**, per organization, identity, and key: `platform.usage.total`, `.work`, and `.kept`.

## Testing an edition

`harnessgateway.testing` is the kit the core's own tests are written with: a platform on a database a test may
empty, a stand-in sandbox, and callers of the API with no network between. An edition also runs the core's suite
on itself, to show that it changes nothing the core does:

```sh
HG_TEST_EXTENSIONS=mine:Mine pytest tests/integration        # in a checkout of the core
```

`tests/integration/edition.py` is a sample edition that uses every seam, and the shortest example of one.
