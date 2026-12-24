# Single sign-on

Showhow works with any OpenID Connect provider, using the authorization code flow with PKCE.

1. In your provider, create a confidential OAuth2/OpenID application.
2. Add the redirect URL shown in Showhow under **Settings → Sign-in**: `https://guides.example.com/api/auth/sso/callback`
3. Copy the issuer URL, client ID and client secret into Showhow, turn on single sign-on and save. Showhow checks the provider's settings before saving.

| Provider | Issuer URL |
| --- | --- |
| Authentik | `https://auth.example.com/application/o/<application-slug>` |
| Microsoft Entra | `https://login.microsoftonline.com/<tenant-id>/v2.0` |
| Google | `https://accounts.google.com` |
| Keycloak | `https://keycloak.example.com/realms/<realm>` |
| Okta | `https://<org>.okta.com` |

## Accounts

- People are matched by the provider's permanent user ID, not by email.
- If someone already has a password account, the two are linked on first sign-in **only when the provider marks the email as verified**. Otherwise anyone who can set an unverified address at the provider could take over an account. In Authentik, recent versions send `email_verified: false` by default; add a scope mapping that returns `true` if you verify addresses.
- **Create accounts on first sign-in** and **Allowed email domains** control who gets in.

## Requiring single sign-on

Sign in with SSO once as an admin, then turn off **Allow signing in with a password**. Showhow won't let you turn it off before that. If the provider is ever down for good, `showhow reset-password` still works on the server, and this turns passwords back on:

```bash
sqlite3 /var/lib/showhow/showhow.db "DELETE FROM settings WHERE key='password_login'"
```
