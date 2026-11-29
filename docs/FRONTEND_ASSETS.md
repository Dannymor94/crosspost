# Local frontend distribution

Run `make frontend-assets` after checkout, before launching the web application directly or running full-page tests. `make run`, CI and Docker build prepare assets automatically. Internet access is required at preparation/build time only. No package install scripts, dynamic versions or fallback CDN.

The fixed upstream packages are React and ReactDOM 18.3.1 (MIT), Preact 10.24.3 (MIT), HTM 3.1.1 (Apache-2.0). Their npm tarball SHA-512 values are pinned in `scripts/prepare_frontend_assets.py`; exact package identity is checked before copying only UMD files and license notices. Generated assets are ignored by Git and included in a prepared wheel or Docker image. Build from a trusted checkout; never run the preparation script on user-supplied packages.

Version changes require independent review of package integrity, notices, browser behavior and CI. System fonts replace external Google Fonts. Provider destination hyperlinks are not runtime script dependencies. No claim of offline publishing or service-worker private caching. Full-page acceptance still requires authenticated synthetic scenarios and real devices.
