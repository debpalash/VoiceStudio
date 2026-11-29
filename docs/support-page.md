# Support page

The headphone-wearing studio cat appears on first-run setup, Home, and Settings → Support. Home credits the current sponsors and links to the source code, Discord, and project email. Select the cat on Home to open Support. Its greeting follows your reduced-motion preference.

Support links to the contributing guide and app licence above the full-width donation panel. Choose an amount and a provider. PayPal carries the selected amount into checkout. GitHub Sponsors and Ko-fi let you choose it on their sites.

Sponsors, VoiceStudio Pro, and contact channels follow in that order at every window width. Sponsor logos link to each sponsor, and Become a sponsor opens the inquiry form. The contact grid puts bug reports, GitHub Issues, email and private security reporting first, followed by community links.

Workspace headers link to Support immediately before Search. Integrations is reachable from the sidebar and opens the directory; sponsored entries carry a Featured badge on their card. There is no app-wide footer, partnership form or sponsor tooltip; sponsor and contact details live on this page and in Settings.


The workspace Pro shortcut (Get Pro when signed out, Upgrade to Pro for signed-in accounts without Pro) and the Support page Pro card open a dedicated `/pro` page; a signed-in Pro account instead sees Get Pro app, which opens the Pro download page on the account dashboard. It leads with $99 per-user yearly, $199 per-user lifetime, and Enterprise contact cards. Pro and Lifetime include user selectors, live totals, and links that preserve the selected plan and quantity on website checkout. The page then presents the proposed application-licensing, batch-rule, revision-history, delivery and preflight benefits. Remote compute devices, remote workers and GPU sharing are VoiceStudio Pro features and are no longer included in the open-source app. Recipes, watch folders and core local generation remain free and unlimited; the Pro and Support introductions do not imply that a purchase unlocks voice cloning. The open-source page does not expose licence activation; that flow belongs to the separate Pro distribution. Checkout stays disabled until the paid tools, quantity fulfilment, merchant offer, and terms pass the release gates. Commercial software distribution terms remain a separate agreement. See [the Pro specification](specs/desktop-pro-page.md).

On the Integrations page, only entries with a built-in setup show Works with VoiceStudio and capability chips; the rest are marked External link. Setup details and source links are recorded in [the directory notes](integration-directory.md).

License keys require OS-backed encryption; activation fails with a storage error
when the keyring is unavailable or Electron selects plaintext storage. Existing
legacy key files remain readable for deactivation.
