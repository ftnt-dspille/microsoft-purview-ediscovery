# docubot chapters

Each folder here is one docubot doc set: specs under `docubot/`, their pages under `content/`. They need the docubot kit; run
them from its folder:

    make chapter T=../../ConnectorsV2/microsoft-purview-ediscovery/docubot/evidence CH=evidence

`labconfig.yaml` holds placeholders. Real values go in `labconfig.local.yaml` beside it, which git ignores.
