# Keycloak for SwimResults

The image behind `auth.swimresults.de`: the official Keycloak image with our login page and "Sign in with Apple".

| What | Where |
|---|---|
| Version of Keycloak | `Dockerfile` (two `FROM` lines) |
| Login page | `themes/swimresults/login`: our `login.css`, pictures and font; everything else comes from Keycloak's theme `keycloak` |
| Sign in with Apple | `providers/`, from [apple-identity-provider-keycloak](https://github.com/klausbetz/apple-identity-provider-keycloak) (its README lists which version fits which Keycloak) |
| Test of an update | `test/` |

## Updating Keycloak

1. Read the [upgrading guide](https://www.keycloak.org/docs/latest/upgrading/).
2. Change the version in the `Dockerfile` and, if needed, the Apple provider.
3. `sh test/run.sh` starts the version that runs on the server with made-up accounts, moves its database to the new version and
   checks logins, tokens, groups, the login page and the registration. It also runs for every pull request.
4. Compare `login.css` with the file of the new version if the login page looks wrong.

A push to `master` publishes the image as `ghcr.io/swimresults/keycloak:master` and with the version as tag. It isn't deployed by
that. Keycloak changes its database at the first start of a new version and there is no way back without a backup.
