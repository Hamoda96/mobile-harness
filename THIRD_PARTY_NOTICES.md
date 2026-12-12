# Third-party notices

mobile-harness is released under the MIT License (see `LICENSE`).

## Code adapted from other projects

None yet. When code from another project is adapted into this repository, its
original copyright and license notice is reproduced in this file, next to the
list of files that contain it.

## Ideas and prior art

These projects shaped the design. No code was copied from them unless listed above.

- **android-agent-harness** (MIT) by Rabee Elkholy: zero-token gates on changed code,
  impacted tests, EN/AR string parity, phone QA profiles.
- **agent-conductor** (MIT): a single lead with role-based agents and resumable state.
- **GitHub Spec Kit** (MIT): consistency checks between the request, the plan and the acceptance criteria.
- **BMAD Method**: PASS / CONCERNS / FAIL / WAIVED quality gates.
- **superpowers** (MIT): systematic, root-cause-first debugging.

## Tools that mobile-harness can install for you

mobile-harness does not bundle these tools. With your consent, it installs them from
their official sources, pinned to exact versions, under their own licenses. See
`src/mobile_harness/catalog/catalog.toml` for the full list, sources and licenses.
