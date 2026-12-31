<!-- markdownlint-disable MD013 -->
<!-- markdownlint-disable MD024 -->

# Changelog

## [0.9.7](https://github.com/reanahub/reana-client/compare/0.9.6...0.9.7) (2026-12-31)


### ⚠ BREAKING CHANGES

* **python:** reana-client no longer installs CWL, Snakemake or Yadage. Workflows of every type are still loaded and validated by the REANA server, so `reana-client run` keeps working for CWL workflows without extra packages. The `reana-cwl-runner` command now needs `pip install 'reana-client[cwl-runner]'`. Upgrading an existing environment does not uninstall packages that earlier releases pulled in; use a fresh virtual environment to obtain the smaller installation.
* **client:** `REANA_SERVER_URL` and `REANA_SERVER_TLS_VERIFY` environment variables are no longer client inputs. Unset them and run `login --server URL`, adding `--no-tls-verify` for a self-signed development server when needed.
* **auth:** Use this client with the OIDC-compatible REANA server and run reana-client login, or supply an issuer-issued JWT. Legacy opaque REANA tokens no longer authenticate. TLS certificate verification is enabled by default; configure REANA_SERVER_CA_CERTS for private certificates. Replace static-token automation with credentials whose refresh-token lifetime and rotation policy fit the job. For a legacy 0.95 alpha cluster, pin reana-client==0.95.0a5 and reana-commons==0.95.0a22.
* **validation:** workflow creation now uploads a raw specification bundle instead of a client-serialized reana_specification JSON body. The lower-level create_workflow(reana_specification, ...) Python API is removed, and direct calls to the generated client.api.create_workflow(reana_specification=...) operation must migrate. Write a raw reana.yaml and call create_workflow_from_bundle().

### Build

* **appimage:** use clear headings and highlight errors ([#841](https://github.com/reanahub/reana-client/issues/841)) ([cf0e385](https://github.com/reanahub/reana-client/commit/cf0e3851d3b54f5802b91337a2a7a821eee69c0c))
* **python:** add support for Python 3.15 ([#781](https://github.com/reanahub/reana-client/issues/781)) ([18af026](https://github.com/reanahub/reana-client/commit/18af026b20df40f442b6b1fa4af545b40c3e37eb))
* **python:** declare licence without deprecated classifier ([#834](https://github.com/reanahub/reana-client/issues/834)) ([ff712b8](https://github.com/reanahub/reana-client/commit/ff712b8501231272b17468dd8aa74703003b55bd))
* **python:** drop workflow engine dependencies ([#810](https://github.com/reanahub/reana-client/issues/810)) ([f80aaf2](https://github.com/reanahub/reana-client/commit/f80aaf27482933e901dca2e91fef2489407514dd))
* **python:** upgrade tablib to version 3 ([#815](https://github.com/reanahub/reana-client/issues/815)) ([f1cf972](https://github.com/reanahub/reana-client/commit/f1cf9721eb5d89d3a588664f7c6fe0717b8c8a8b))


### Features

* **auth:** add OIDC login and credential management ([#777](https://github.com/reanahub/reana-client/issues/777)) ([fc63653](https://github.com/reanahub/reana-client/commit/fc63653a8c89d1d58a9925d6280e34836d8d77af))
* **auth:** add token command to print the access token ([#823](https://github.com/reanahub/reana-client/issues/823)) ([6e1f9ab](https://github.com/reanahub/reana-client/commit/6e1f9ab4e22fa8223ba006e62574dd55ffab9324)), refs [#822](https://github.com/reanahub/reana-client/issues/822)
* **auth:** use server-advertised login callback port ([#806](https://github.com/reanahub/reana-client/issues/806)) ([941d9a6](https://github.com/reanahub/reana-client/commit/941d9a64e7d86d2e15d1efdfbe74e85dcc570b39))
* **client:** improve compatibility with newer REANA servers ([#839](https://github.com/reanahub/reana-client/issues/839)) ([e284d35](https://github.com/reanahub/reana-client/commit/e284d3570c1b46e73b837c643eac088b057eb7c4)), refs [#838](https://github.com/reanahub/reana-client/issues/838)
* **client:** manage saved REANA server connections ([#796](https://github.com/reanahub/reana-client/issues/796)) ([dd273d6](https://github.com/reanahub/reana-client/commit/dd273d62a5585c08bae3818e5d60361c642ec55b))
* **client:** save server and TLS settings at login ([#793](https://github.com/reanahub/reana-client/issues/793)) ([15fbaa7](https://github.com/reanahub/reana-client/commit/15fbaa7335bdb63d84e623a020f2b4209aec4fb7))
* **client:** tell REANA servers the client name and version ([#837](https://github.com/reanahub/reana-client/issues/837)) ([6e6a8c4](https://github.com/reanahub/reana-client/commit/6e6a8c4b3c9c0f114f409f0792d83c85d645e51f)), refs [#818](https://github.com/reanahub/reana-client/issues/818)
* **cli:** exit `diff` with 1 when workflows differ ([#860](https://github.com/reanahub/reana-client/issues/860)) ([5202404](https://github.com/reanahub/reana-client/commit/52024044df9cc778c5704da21b590eb73660468b))
* **cli:** style `diff` and `logs` headings like other headings ([#860](https://github.com/reanahub/reana-client/issues/860)) ([f83413e](https://github.com/reanahub/reana-client/commit/f83413e30c2460b797d22bdb5fd2246cd5d22b75))
* **cli:** use clear headings and highlight errors ([#841](https://github.com/reanahub/reana-client/issues/841)) ([b346ddb](https://github.com/reanahub/reana-client/commit/b346ddb49fcc143fe3beb7aea93562cf5587d0ce))
* **info:** display server-side quota period settings ([#772](https://github.com/reanahub/reana-client/issues/772)) ([3141bc0](https://github.com/reanahub/reana-client/commit/3141bc0349fe1ec928d5e8f0e901c1904e1f2641)), refs [#771](https://github.com/reanahub/reana-client/issues/771)
* **quotas:** show quota period in quota-show ([#772](https://github.com/reanahub/reana-client/issues/772)) ([0cf2b53](https://github.com/reanahub/reana-client/commit/0cf2b53b076c496c3b4377b1bd0bf14f09b7ee22)), refs [#771](https://github.com/reanahub/reana-client/issues/771)
* **utils:** show Dask service logs ([#769](https://github.com/reanahub/reana-client/issues/769)) ([36f23b2](https://github.com/reanahub/reana-client/commit/36f23b2c06141ffed87ec164ebff1b458c8a970a)), refs [#768](https://github.com/reanahub/reana-client/issues/768)
* **validation:** add workflow image vetting to validate command ([#749](https://github.com/reanahub/reana-client/issues/749)) ([56ec5b0](https://github.com/reanahub/reana-client/commit/56ec5b0206a6ebe0d0be951749394e76e02be1a3))
* **validation:** move workflow loading and validation to server ([#779](https://github.com/reanahub/reana-client/issues/779)) ([619acaf](https://github.com/reanahub/reana-client/commit/619acaf9f9cd1bb092c8059837996d4d5ab9088d))
* **workflow:** add JSON output for sharing commands ([#750](https://github.com/reanahub/reana-client/issues/750)) ([eac1fb9](https://github.com/reanahub/reana-client/commit/eac1fb92284ce1a5fdf3eebba01daae629cbc89d)), refs [#712](https://github.com/reanahub/reana-client/issues/712)
* **workflow:** guard deletion of restarted runs ([#759](https://github.com/reanahub/reana-client/issues/759)) ([9b298bf](https://github.com/reanahub/reana-client/commit/9b298bf14d1f2a7833b87f092a85d3b4d1c09401))
* **workflow:** validate restart overrides on server ([#814](https://github.com/reanahub/reana-client/issues/814)) ([1e40755](https://github.com/reanahub/reana-client/commit/1e40755732ab4275f30446293d711707e329942d))


### Bug fixes

* **api:** return workflow submission responses as dicts ([#799](https://github.com/reanahub/reana-client/issues/799)) ([47d853c](https://github.com/reanahub/reana-client/commit/47d853c151a4a637187e8bd7ff490e223931d4c5))
* **auth:** accept only the home URL of a REANA server ([#832](https://github.com/reanahub/reana-client/issues/832)) ([315c2bd](https://github.com/reanahub/reana-client/commit/315c2bd900be0a10f0e8bb547c930c2487fb90c0))
* **auth:** explain login failures against legacy servers ([#800](https://github.com/reanahub/reana-client/issues/800)) ([ccfdaf0](https://github.com/reanahub/reana-client/commit/ccfdaf0a580d583e7df6667b6bfacca5ca22f415))
* **auth:** keep token expiry up-to-date after failed login ([#804](https://github.com/reanahub/reana-client/issues/804)) ([cee8b1e](https://github.com/reanahub/reana-client/commit/cee8b1e028c62f18f18a51f651c1ebb5fd372209)), refs [#789](https://github.com/reanahub/reana-client/issues/789)
* **auth:** refresh access token during long-running commands ([#824](https://github.com/reanahub/reana-client/issues/824)) ([42e0aab](https://github.com/reanahub/reana-client/commit/42e0aab9b10579a84f7faa966ddc859a6a52e78a)), refs [#821](https://github.com/reanahub/reana-client/issues/821)
* **auth:** refresh access token when its saved expiry is invalid ([#794](https://github.com/reanahub/reana-client/issues/794)) ([bf11cf2](https://github.com/reanahub/reana-client/commit/bf11cf244a7106c8f216b6ddf4a2e0145428ff5b)), refs [#790](https://github.com/reanahub/reana-client/issues/790)
* **auth:** warn about disabled TLS verification only at login ([#830](https://github.com/reanahub/reana-client/issues/830)) ([a0b54a1](https://github.com/reanahub/reana-client/commit/a0b54a1ba30a24982c1bb4a871b1a418610c1add)), refs [#828](https://github.com/reanahub/reana-client/issues/828)
* **cli:** accept upper-case keys in logs filters ([#871](https://github.com/reanahub/reana-client/issues/871)) ([8eadd67](https://github.com/reanahub/reana-client/commit/8eadd670a5d94c6e2702323cd7b442b40fce4a71))
* **cli:** clarify `diff` output for identical workflow runs ([#862](https://github.com/reanahub/reana-client/issues/862)) ([08a43b0](https://github.com/reanahub/reana-client/commit/08a43b0edeff4b35a0df74c338e65120f6d0957d))
* **cli:** correct typo in graceful stop message ([#869](https://github.com/reanahub/reana-client/issues/869)) ([2e2cdbf](https://github.com/reanahub/reana-client/commit/2e2cdbf12be0c420a748e5325d2dbb081db1b3f0))
* **cli:** exit quietly when piped output is no longer read ([#848](https://github.com/reanahub/reana-client/issues/848)) ([60a2c12](https://github.com/reanahub/reana-client/commit/60a2c1262392636a8fc0eb6c5e0e0f101617afb6)), refs [#150](https://github.com/reanahub/reana-client/issues/150)
* **cli:** exit with 2 for invalid option values and combinations ([#832](https://github.com/reanahub/reana-client/issues/832)) ([4194e92](https://github.com/reanahub/reana-client/commit/4194e928ccd8d3945731e5cd3ab59865d94ded0c))
* **cli:** fail clearly when workflow logs cannot be followed ([#868](https://github.com/reanahub/reana-client/issues/868)) ([647bd7c](https://github.com/reanahub/reana-client/commit/647bd7c0c6e06048c39c3be295c1151358477ce7))
* **cli:** harmonise transport diagnostics across commands ([#805](https://github.com/reanahub/reana-client/issues/805)) ([9380e99](https://github.com/reanahub/reana-client/commit/9380e991ed6deb0f3a7ac05a9aeaa0dd302a3627)), refs [#797](https://github.com/reanahub/reana-client/issues/797)
* **cli:** indent JSON output and sort fields alphabetically ([#852](https://github.com/reanahub/reana-client/issues/852)) ([e7c85a2](https://github.com/reanahub/reana-client/commit/e7c85a24f19e61aa6eb78477e3e4daa542dfb7b2))
* **cli:** keep equals signs in filter values ([#866](https://github.com/reanahub/reana-client/issues/866)) ([74d1381](https://github.com/reanahub/reana-client/commit/74d1381792aa305e6ed5645271786cbf9639410b))
* **cli:** keep reporting missing test files in the test command ([#867](https://github.com/reanahub/reana-client/issues/867)) ([a6edce9](https://github.com/reanahub/reana-client/commit/a6edce9f0587c3cd11f52b1cb841a4389bd60459))
* **cli:** match `info --json` output to the server reply ([#849](https://github.com/reanahub/reana-client/issues/849)) ([b76fe89](https://github.com/reanahub/reana-client/commit/b76fe892d35090ee0f9f094b54022ba2b1361ac5))
* **cli:** print full CWL runner output containing FinalOutput ([#870](https://github.com/reanahub/reana-client/issues/870)) ([53a1290](https://github.com/reanahub/reana-client/commit/53a12901aa8a0ca17ac7d8bda4c0d7217746f41d))
* **cli:** print the whole reply in `logs` JSON output ([#863](https://github.com/reanahub/reana-client/issues/863)) ([bc0dc57](https://github.com/reanahub/reana-client/commit/bc0dc57f1ed455d4698c95f3af2f80dc8c26bcc7))
* **cli:** print warnings and notes to standard error ([#829](https://github.com/reanahub/reana-client/issues/829)) ([95b49f9](https://github.com/reanahub/reana-client/commit/95b49f9981978bcb4985f8f0931a13d7b9cb4323)), refs [#817](https://github.com/reanahub/reana-client/issues/817)
* **cli:** reject unknown columns in formatted output ([#871](https://github.com/reanahub/reana-client/issues/871)) ([df5ce6d](https://github.com/reanahub/reana-client/commit/df5ce6d2f4920cff7c929fb6222b49cf4d059153))
* **cli:** reject unknown sort columns in workflow list ([#873](https://github.com/reanahub/reana-client/issues/873)) ([3ea2995](https://github.com/reanahub/reana-client/commit/3ea2995a9eb0c857f2e84aae0c38d835c601d65d))
* **cli:** require the REANA specification to be a regular file ([#842](https://github.com/reanahub/reana-client/issues/842)) ([3734863](https://github.com/reanahub/reana-client/commit/37348637e3ad7e9885aeb970460f02fdc4024882))
* **cli:** show `-` for unknown workspace sizes in `list` ([#851](https://github.com/reanahub/reana-client/issues/851)) ([c8c92f8](https://github.com/reanahub/reana-client/commit/c8c92f83cbb1b1279d4bf7077c365ce624217d01))
* **cli:** show `diff` specification sections in a fixed order ([#857](https://github.com/reanahub/reana-client/issues/857)) ([5749bdc](https://github.com/reanahub/reana-client/commit/5749bdc0477c19fd9105aedf6f0fc341a6054426))
* **cli:** show empty lines of `diff` output ([#860](https://github.com/reanahub/reana-client/issues/860)) ([7630a4d](https://github.com/reanahub/reana-client/commit/7630a4dc5ed67c6725c1b77e6c834e43c11eb2da))
* **cli:** show only the email in `ping` when no full name is set ([#855](https://github.com/reanahub/reana-client/issues/855)) ([f820e2a](https://github.com/reanahub/reana-client/commit/f820e2ab8725d89c234440c7b9e03b6a937e314a))
* **cli:** show repeated log lines when following logs ([#865](https://github.com/reanahub/reana-client/issues/865)) ([e7458cd](https://github.com/reanahub/reana-client/commit/e7458cd6918c22e05b11728bd4338742b9c126fc))
* **cli:** stop the CWL runner waiting on failed workflows ([#864](https://github.com/reanahub/reana-client/issues/864)) ([a91fd97](https://github.com/reanahub/reana-client/commit/a91fd975ca6db349ac83c744dcc4e42b876a5dbe))
* **cli:** stop waiting for a server that does not reply ([#827](https://github.com/reanahub/reana-client/issues/827)) ([b8548e5](https://github.com/reanahub/reana-client/commit/b8548e5ba0fa8af95471ee1d8bec584fa8ea8394)), refs [#826](https://github.com/reanahub/reana-client/issues/826)
* **cli:** suggest `list --sessions` for incomplete session URLs ([#801](https://github.com/reanahub/reana-client/issues/801)) ([8b3b5bb](https://github.com/reanahub/reana-client/commit/8b3b5bb9ea9944748e871259c7642faa8864b704)), refs [#791](https://github.com/reanahub/reana-client/issues/791)
* **cli:** use JSON value types in `--json` output ([#840](https://github.com/reanahub/reana-client/issues/840)) ([baccfd4](https://github.com/reanahub/reana-client/commit/baccfd451ac0c3c10a61f0d59056a11c41da0e28)), refs [#816](https://github.com/reanahub/reana-client/issues/816)
* **cli:** warn when `diff` cannot compare workspaces completely ([#861](https://github.com/reanahub/reana-client/issues/861)) ([eff5ee6](https://github.com/reanahub/reana-client/commit/eff5ee61fe677e0743ab481e0c693b340f4cb4ec))
* **cli:** warn when sessions close after zero days of inactivity ([#853](https://github.com/reanahub/reana-client/issues/853)) ([26d5ae3](https://github.com/reanahub/reana-client/commit/26d5ae3ca84d0c176922324f5a5723deeaea8cf5))
* **config:** use glob for egg-info in flake8 exclude ([#745](https://github.com/reanahub/reana-client/issues/745)) ([59059f6](https://github.com/reanahub/reana-client/commit/59059f6841cfea35194ec3ea3062974e700b535b))
* **files:** keep downloaded files inside the output directory ([#825](https://github.com/reanahub/reana-client/issues/825)) ([64513c5](https://github.com/reanahub/reana-client/commit/64513c5684d18f4c627a2d3a8ce83df17b5900ae))
* **files:** keep upload paths intact in rare directory layouts ([#844](https://github.com/reanahub/reana-client/issues/844)) ([a87b521](https://github.com/reanahub/reana-client/commit/a87b5212a7eb22c9eca38e6e78c7baf08e7e6c0f))
* **files:** name the skipped symlink when uploading ([#833](https://github.com/reanahub/reana-client/issues/833)) ([c606af5](https://github.com/reanahub/reana-client/commit/c606af591a25a052315d02ad5caea2ced3635864))
* **files:** show uploaded files relative to the workspace ([#843](https://github.com/reanahub/reana-client/issues/843)) ([e0a328a](https://github.com/reanahub/reana-client/commit/e0a328a9cc576fb178ce72c106fde1aae8ffd443))
* **workflow:** accept equals signs in parameter and option values ([#831](https://github.com/reanahub/reana-client/issues/831)) ([4d993da](https://github.com/reanahub/reana-client/commit/4d993dac6ef901b298fb8d68d1830087e1888888))
* **workflow:** complete interrupted deletions when run again ([#874](https://github.com/reanahub/reana-client/issues/874)) ([e7b91bc](https://github.com/reanahub/reana-client/commit/e7b91bcf0de0bd69e7971088bd977b45ac1c5d7a))
* **workflow:** find restarts among all runs when deleting ([#875](https://github.com/reanahub/reana-client/issues/875)) ([2a06a44](https://github.com/reanahub/reana-client/commit/2a06a443467209f5a8ca1cc273208d0450233dd9))


### Performance improvements

* **cli:** fetch fewer job logs in CWL runner polls ([#870](https://github.com/reanahub/reana-client/issues/870)) ([2dc2ecd](https://github.com/reanahub/reana-client/commit/2dc2ecd2de84b4ce35ab78105d40cfd2317ce34a))


### Code refactoring

* **pytest:** drop pytest-reana for reana-commons[tests] ([#770](https://github.com/reanahub/reana-client/issues/770)) ([50b45a1](https://github.com/reanahub/reana-client/commit/50b45a1881166b29523ba83dceafb3bb8e299fed))


### Test suite

* **cli:** bound polling in CWL runner token-refresh test ([#870](https://github.com/reanahub/reana-client/issues/870)) ([7b32e5f](https://github.com/reanahub/reana-client/commit/7b32e5fe9a22a11bef25248302131063825d87ad))
* **snakemake:** cover container image validation ([#775](https://github.com/reanahub/reana-client/issues/775)) ([a381927](https://github.com/reanahub/reana-client/commit/a381927bf7439b96e160e3930af03394457d8e9a))


### Continuous integration

* **actions:** upgrade GitHub actions to latest versions ([#836](https://github.com/reanahub/reana-client/issues/836)) ([3f5a057](https://github.com/reanahub/reana-client/commit/3f5a057a8862936889fad208508eada8834ac615))
* **codecov:** fix matrix condition for Codecov Coverage ([#782](https://github.com/reanahub/reana-client/issues/782)) ([3158bf5](https://github.com/reanahub/reana-client/commit/3158bf5f4908a55488ab976b00fe188d86fcf13d))
* **docker:** remove unused image release job ([#835](https://github.com/reanahub/reana-client/issues/835)) ([45ce294](https://github.com/reanahub/reana-client/commit/45ce2944da1188f890efd0873ab67d14eb95e924))
* **docs:** compare only generated CLI reference regions ([#802](https://github.com/reanahub/reana-client/issues/802)) ([20b3b62](https://github.com/reanahub/reana-client/commit/20b3b62f0b786fd9cd1c4546d18dc5ba766e535b)), refs [#788](https://github.com/reanahub/reana-client/issues/788)
* **release-please:** upgrade action to v5 ([#784](https://github.com/reanahub/reana-client/issues/784)) ([8f20dee](https://github.com/reanahub/reana-client/commit/8f20dee9caa3d8240ae1d67e3a6915e9d435e059))
* **run-tests:** use clear headings and highlight errors ([#841](https://github.com/reanahub/reana-client/issues/841)) ([581f8da](https://github.com/reanahub/reana-client/commit/581f8dab99430881ef477a417ae64caec17e0acc))


### Documentation

* **client:** list the keys of workflow status replies ([#856](https://github.com/reanahub/reana-client/issues/856)) ([7e7be54](https://github.com/reanahub/reana-client/commit/7e7be5427e5f07a27abc9c293aecfb689e373689))
* **readme:** remove version clause from reana.yaml example ([#820](https://github.com/reanahub/reana-client/issues/820)) ([db17eff](https://github.com/reanahub/reana-client/commit/db17eff4277ccb140af28122bb55fa665999ca14))

## [0.9.6](https://github.com/reanahub/reana-client/compare/0.9.5...0.9.6) (2026-03-25)

### Bug fixes

* **cli:** suppress pkg_resources deprecation warning ([#764](https://github.com/reanahub/reana-client/issues/764)) ([69105b7](https://github.com/reanahub/reana-client/commit/69105b7b5046450659b8aaeb77e4b28d7ddd1293))

## [0.9.5](https://github.com/reanahub/reana-client/compare/0.9.4...0.9.5) (2026-03-24)

### Build

* **docker:** add build deps for jq and lxml ([#763](https://github.com/reanahub/reana-client/issues/763)) ([9a04527](https://github.com/reanahub/reana-client/commit/9a04527aa15ca38c66cc24e118832cb433f654c4))
* **python:** pin setuptools below 81 ([#763](https://github.com/reanahub/reana-client/issues/763)) ([7d35fa0](https://github.com/reanahub/reana-client/commit/7d35fa0b55bde963fb9300feb40d4b94e4f5e369)), closes [#761](https://github.com/reanahub/reana-client/issues/761)

### Continuous integration

* **python:** run all matrix jobs without fast failing ([#763](https://github.com/reanahub/reana-client/issues/763)) ([8e79aaa](https://github.com/reanahub/reana-client/commit/8e79aaa686b19a1776ee88cd7b0bad36da8adf35))
* **runners:** upgrade CI runners to Ubuntu 22.04 ([#741](https://github.com/reanahub/reana-client/issues/741)) ([639992a](https://github.com/reanahub/reana-client/commit/639992a3c13a3b601541f0a04c48afd33008ac62))

## [0.9.4](https://github.com/reanahub/reana-client/compare/0.9.3...0.9.4) (2024-11-29)

### Build

* **docker:** create `reana-client` container image ([#710](https://github.com/reanahub/reana-client/issues/710)) ([2c99c5d](https://github.com/reanahub/reana-client/commit/2c99c5d1bd36e4303885875375085f7d714e8732)), closes [#709](https://github.com/reanahub/reana-client/issues/709)
* **python:** add support for Python 3.13 ([#736](https://github.com/reanahub/reana-client/issues/736)) ([fd9b944](https://github.com/reanahub/reana-client/commit/fd9b9446d58f21cc6e57b343874d55433532c959))
* **python:** bump shared REANA packages as of 2024-11-28 ([#736](https://github.com/reanahub/reana-client/issues/736)) ([778df03](https://github.com/reanahub/reana-client/commit/778df037dbeb1340478060e7f913dfff7c0235e5))

### Continuous integration

* **actions:** pin setuptools 70 ([#728](https://github.com/reanahub/reana-client/issues/728)) ([0a4bcc7](https://github.com/reanahub/reana-client/commit/0a4bcc79af33dd00a6a03216be32d10000bb432b))

### Documentation

* **cli:** fix `open` command documentation typo ([#728](https://github.com/reanahub/reana-client/issues/728)) ([c822dd6](https://github.com/reanahub/reana-client/commit/c822dd6570d5474e535be83d0ee4beb44ecee85b))

## [0.9.3](https://github.com/reanahub/reana-client/compare/0.9.2...0.9.3) (2024-03-13)

### Build

* **appimage:** upgrade to Python 3.8.18 ([#704](https://github.com/reanahub/reana-client/issues/704)) ([783c17a](https://github.com/reanahub/reana-client/commit/783c17a97c265d0d3cfe97857dc414c6bd7c8b11))

### Bug fixes

* **status:** display correct duration of stopped workflows ([#701](https://github.com/reanahub/reana-client/issues/701)) ([b53def8](https://github.com/reanahub/reana-client/commit/b53def8dd3246b10d4da0f2367710af0911e284c)), closes [#699](https://github.com/reanahub/reana-client/issues/699)

### Code refactoring

* **docs:** move from reST to Markdown ([#703](https://github.com/reanahub/reana-client/issues/703)) ([c9c4d53](https://github.com/reanahub/reana-client/commit/c9c4d530eb3e1e3d6996fe71821116815c8eaba3))

### Code style

* **black:** format with black v24 ([#702](https://github.com/reanahub/reana-client/issues/702)) ([02dc830](https://github.com/reanahub/reana-client/commit/02dc83009a6477c1ae045f4e1a6ea9f9e66640fb))

### Test suite

* **snakemake:** allow running Snakemake 7 tests on Python 3.11+ ([#700](https://github.com/reanahub/reana-client/issues/700)) ([8ad7ff1](https://github.com/reanahub/reana-client/commit/8ad7ff19e98d1f9231af65bf608d408031546a3e)), closes [#655](https://github.com/reanahub/reana-client/issues/655)

### Continuous integration

* **commitlint:** addition of commit message linter ([#695](https://github.com/reanahub/reana-client/issues/695)) ([2de7d61](https://github.com/reanahub/reana-client/commit/2de7d61db96693e8ee9c3ac555aef9dbfd7bb4bc))
* **commitlint:** allow release commit style ([#708](https://github.com/reanahub/reana-client/issues/708)) ([f552752](https://github.com/reanahub/reana-client/commit/f55275296cd6cc72b4d21d89f51442842cb15d30))
* **commitlint:** check for the presence of concrete PR number ([#698](https://github.com/reanahub/reana-client/issues/698)) ([fa5b7c7](https://github.com/reanahub/reana-client/commit/fa5b7c76eb25bfb1591e6fae4a142d975e14b937))
* **pytest:** install `tests` package variant instead of `all` ([#703](https://github.com/reanahub/reana-client/issues/703)) ([fe0b00a](https://github.com/reanahub/reana-client/commit/fe0b00af1ad7b79ec607de7b810f597a3d6df93a))
* **release-please:** initial configuration ([#695](https://github.com/reanahub/reana-client/issues/695)) ([5b278f1](https://github.com/reanahub/reana-client/commit/5b278f131b59d3ecfd3c7f129040a126cd01b60a))
* **shellcheck:** fix exit code propagation ([#698](https://github.com/reanahub/reana-client/issues/698)) ([fe696ea](https://github.com/reanahub/reana-client/commit/fe696eae4cef119b29784ab80ec03d3f4cc089ea))

### Documentation

* **authors:** complete list of contributors ([#705](https://github.com/reanahub/reana-client/issues/705)) ([875997c](https://github.com/reanahub/reana-client/commit/875997c06e657d3e19e1af32324127caa2b1a9c5))

## 0.9.2 (2023-12-19)

* Changes `validate` command to show detailed errors when the specification file is not a valid YAML file.
* Changes the validation of specification files to show improved validation warnings, which also indicate where unexpected properties are located in the file.
* Fixes `create_workflow_from_json` API function to always load and send the workflow specification to the server.
* Fixes `list` command to accept case-insensitive column names when sorting the returned workflow runs via the `--sort` option.
* Fixes `run` wrapper command for workflows that do not contain `inputs` clause in their specification.

## 0.9.1 (2023-09-27)

* Adds support for Python 3.12.
* Adds `prune` command to delete all intermediate files of a given workflow. Use with care.
* Changes `open` command to inform user about the auto-closure of interactive sessions after a certain inactivity timeout.
* Changes `validate` command to display non-critical validation warnings when checking the REANA specification file.
* Fixes `list` command to correctly list workflows when sorting them by their run number or by the size of their workspace.
* Fixes `du` command help message typo.
* Fixes `validation --environments` command to correctly handle fully-qualified image names.

## 0.9.0 (2023-01-26)

* Adds support for Python 3.11.
* Adds support for `.gitignore` and `.reanaignore` to specify files that should not be uploaded to REANA.
* Adds `retention-rules-list` command to list the retention rules of a workflow.
* Changes REANA specification loading and validation functionalities by porting some of the logic to `reana-commons`.
* Changes `create` and `restart` commands to always upload the REANA specification file.
* Changes `delete` command to always delete the workflow's workspace.
* Changes `delete_workflow` Python API function to always delete the workflow's workspace.
* Changes `download` command to add the possibility to write files to the standard output via `-o -` option.
* Changes `list` command to hide deleted workflows by default.
* Changes `list` command to allow displaying deleted workflows via `--all` and `--show-deleted-runs` options.
* Changes `list` and `status` commands to allow displaying the duration of workflows with the `--include-duration` option.
* Changes `mv` command to allow moving files while a workflow is running.
* Changes `upload` command to prevent uploading symlinks.
* Changes `validation --environment` command to use Docker registry v2 APIs to check that a Docker image exists in DockerHub.
* Fixes `list` command to highlight the workflow specified in `REANA_WORKON` correctly.
* Fixes `secrets-delete` command error message when deleting non existing secrets.
* Fixes `start` command to report failed workflows as errors.
* Fixes `start` and `run` commands to correctly follow the execution of the workflow until termination.
* Fixes `status` command to respect output format provided by the `--format` option.
* Fixes `upload` command to report when input directories are listed under the `files` section in the REANA specification file and vice versa.
* Fixes `validate --environment` command to detect illegal whitespace characters in Docker image names.

## 0.8.1 (2022-02-15)

* Adds support for creating reana-client standalone AppImage executables.
* Adds support for Python 3.10.
* Adds workflow name validation for `create_workflow_from_json()` Python API function.
* Fixes formatting of error messages and sets appropriate exit status codes.

## 0.8.0 (2021-11-24)

* Adds support for running and validating Snakemake workflows.
* Adds support for `outputs.directories` in `reana.yaml` allowing to easily download output directories.
* Adds new command `quota-show` to retrieve information about total CPU and Disk usage and quota limits.
* Adds new command `info` that retrieves general information about the cluster, such as available workspace path settings.
* Changes `validate` command to add the possibility to check the workflow against server capabilities such as desired workspace path via `--server-capabilities` option.
* Changes `list` command to add the possibility to filter by workflow status and search by workflow name via `--filter` option.
* Changes `list` command to add the possibility to filter and display all the runs of a given workflow via `-w` option.
* Changes `list` command to stop including workflow progress and workspace size by default. Please use new options `--include-progress` and `--include-workspace-size` to show this information.
* Changes `list --sessions` command to display the status of interactive sessions.
* Changes `logs` command to display also the start and finish times of individual jobs.
* Changes `ls` command to add the possibility to filter by file name, size and last-modified values via `--filter` option.
* Changes `du` command to add the possibility filter by file name and size via `--filter` option.
* Changes `delete` command to prevent hard-deletion of workflows.
* Changes Yadage workflow specification loading to be done in `reana-commons`.
* Changes CWL workflow engine to `cwltool` version `3.1.20210628163208`.
* Removes support for Python 2.7. Please use Python 3.6 or higher from now on.

## 0.7.5 (2021-07-05)

* Changes workflow validation to display more granular output.
* Changes workflow parameters validation to warn about misused parameters for each step.
* Changes dependencies to unpin six so that client may be installed in more contexts.
* Fixes environment image validation not to test repetitively the same image.
* Fixes `upload_to_server()` Python API function to silently skip uploading in case of none-like inputs.

## 0.7.4 (2021-04-28)

* Adds support of wildcard patterns to `ls` command.
* Adds support of directory download and wildcard patterns to `download` command.
* Changes `list` command to include deleted workflows by default.
* Fixes environment image validation info message where UIDs were switched.

## 0.7.3 (2021-03-24)

* Adds validation of workflow input parameters to the `validate` command.
* Adds optional validation of workflow environment images (`--environments`) to the `validate` command.

## 0.7.2 (2021-01-15)

* Adds support for Python 3.9.
* Fixes exception handling when uploading files.
* Fixes minor code warnings.
* Fixes traling slash issue from user exported REANA_SERVER_URL.

## 0.7.1 (2020-11-10)

* Changes `ping` command output to include REANA client and server version information.
* Fixes `upload` command to properly display errors.

## 0.7.0 (2020-10-20)

* Adds option to `logs` command to filter job logs according to compute backend, docker image, status and step name.
* Adds new `restart` command to restart previously run or failed workflows.
* Adds possibility to specify operational options in the `reana.yaml` of the workflow.
* Fixes user experience by preventing dots as part of the workflow name to avoid confusion with restart runs.
* Changes `du` command output format.
* Changes file loading to optimise CLI performance.
* Changes `logs` command to enhance formatting using marks and colours.
* Changes from Bravado to requests to improve download performance.
* Changes `ping` command to perform user access token validation.
* Changes defaults to accept both `reana.yaml` and `reana.yml` filenames.
* Changes `diff` command to improve output formatting.
* Changes code formatting to respect `black` coding style.
* Changes documentation to single-page layout.

## 0.6.1 (2020-06-09)

* Fixes installation troubles for REANA 0.6.x release series by pinning several
  dependencies.

## 0.6.0 (2019-12-27)

* Introduces user secrets management commands `secrets-add`,
  `secrets-list` and `secrets-delete`.
* Enhances `run` and `create` commands to allow specifying
  workfow via the `--workflow` flag.
* Introduces new command `version` to report client version.
* Fixes `upload` command behaviour for uploading very large files.
* Simplifies `run` command by removing free upload parameters.
* Upgrades `cwltool` to 1.0.20191022103248.
* Disables SSL verification warnings when talking to self-signed server
  certificates.

## 0.5.0 (2019-04-24)

* Introduces new `resources` field in `reana.yaml` specification file
  allowing to declare computing resources needed for workflow runs, such as the
  CVMFS repositories via `cvmfs` subfield.
* Improves `reana-client` embedded command-line documentation (`-help`) by
  grouping commands and providing concrete usage examples for all commands.
* Enhances workflow `start` command allowing to override input parameters
  (`--parameter`) and to specify additional operational options
  (`--option`).
* Introduces new workflow `run` wrapper command that creates workflow, uploads
  its input data and code and starts its execution.
* Introduces new workflow `stop` command for stopping a running workflow.
* Enhances workflow `logs` command output capabilities via new `--json`
  option.
* Introduces new workflow `diff` command for comparing two workflow runs.
* Introduces new workflow `delete` command for deleting one or more workflow
  runs.
* Introduces new session `open` command allowing to run interactive sessions
  such as Jupyter notebook upon workflow workspace.
* Introduces new session `close` command for closing interactive sessions.
* Renames past `workflows` command to `list` allowing to list both workflow
  runs and interactive sessions.
* Introduces new workspace `du` command for checking workspace disk usage.
* Introduces new workspace `mv` command for moving files within workspace.
* Introduces new workspace `rm` command for removing files within workspace.
* Renames past workspace `list` command to `ls` allowing to list workspace
  files. Enhances its output capabilities via new `--format` option.
* Introduces new API function `create_workflow_from_json()` which allows
  developers and third-party systems to create workflows directly from JSON
  specification.

## 0.4.0 (2018-11-07)

* Enhances test suite and increases code coverage.
* Changes license to MIT.

## 0.3.1 (2018-09-25)

* Amends upload and download commands that will now upload/download all the
  files specified in `reana.yaml` in case no arguments are provided.
* Fixes `status` command's JSON output mode.
* Upgrades CWL reference implementation to version `1.0.20180912090223`.
* Renames Serial workflow operational parameter from ``` CACHING``to ``CACHE ```.
* Adds support for Python 3.7.

## 0.3.0 (2018-08-10)

* Adds support for
  [Serial workflows](http://reana-workflow-engine-serial.readthedocs.io/en/latest/).

* CLI refactored to a flat design:

  * `inputs`/`outputs`/`code` removed, everything is a file managed
    with upload/download/list commands.
  * Removes `workflow` command, workflows are managed with
    `create`/`start`/`status`.

* Removes `analyes` command, now `validate` is first level command.

* `status` now shows the selected workflow progress and current command on
  verbose mode.

* Requires the usage of an access token to talk to REANA Server.

* Fixes bug when uploading binary files.

* Supports addition of workflow engine parameters when using `start` for
  serial workflows.

* Improves error messages.

## 0.2.0 (2018-04-20)

* Adds support for Common Workflow Language workflows.
* Adds support for persistent user-selected workflow names.
* Enables file and directory input uploading using absolute paths.
* Adds new `status` command to display the current status of the client.
* Reduces verbosity level for commands and improves error messages.

## 0.1.0 (2018-01-30)

* Initial public release.
