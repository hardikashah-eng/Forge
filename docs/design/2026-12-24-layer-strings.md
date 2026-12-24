# A plain-string layer in `.forge/layers.yaml` is one prefix

## Problem

Structure reads `.forge/layers.yaml` as a list of layers, each a list of module or path
prefixes. `_layers` turned every entry into `list(layer)`. For a layer written as a plain
string, the natural YAML for a one-module layer, that splits the string into letters:

```text
layers:
  - pkg.api        # read as ["p", "k", "g", ".", "a", "p", "i"]
  - pkg.storage
```

No module is named `p` or starts with `p.`, so the layer matches nothing and the
`layers` signal stays 0 however many upward imports the PR adds. Nothing warns.

## Change

`_layers` keeps a string entry whole, as a one-item list. List entries are read as
before. `_layer_of`, the signal, its weights and the spec are unchanged.

## What can move

Only repos whose `layers.yaml` has string entries. There, upward imports into or out of
those layers now count in the Structure `layers` signal, so Structure can drop (by up to
25 points at 2 or more violations) and fall below the review threshold of 60. The block
gate (new cycles) is unaffected. List-only layer files score exactly as before.

## Trade-offs and assumptions

- Assumes a string entry means one prefix. The spec only shows the list form; reading a
  string as its letters can never be what an author meant.
- Malformed YAML, or a top level that is not a mapping, still raises. The spec promises
  no friendly error for this file; that is left for a separate change.
