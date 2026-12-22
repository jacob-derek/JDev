# Archive and alternate-file provenance

This note records what repository history and archive directory listings establish. Archives were listed in place; they were not extracted or executed. Git history was read only.

## Committed archive contents

| Artifact | Observed contents | What it represents |
|---|---|---|
| `jfiles-repaginado.tar.gz` | `jcore/JFiles.py`, `jcore/jfcore.py`, `jfiles-picker`, `INSTALAR-SELETOR.md`, changelog, and JFiles tests | A packaged snapshot of the JFiles repagination/chooser work, not another installed JFiles program. |
| `jrun.tar.gz` | `jcore/JRun.py`, `jcore/jrcore.py`, changelog, and `tests/test_jrcore.py` | Snapshot of the JRun command-launcher implementation. |
| `jwm-logs.tar.gz` | `jcore/JWM.py`, `jcore/jlog.py`, `tests/test_jlog.py`, changelog | Historical snapshot associated with JWM logging work. |
| `chessyou-0.2.tar.gz` | Added in commit `d07a203`, removed in `0350234` | A prior packaged ChessYou release artifact; current source package is the `chessyou/` directory. |

The `tar -tzf` listing confirms filenames only. It does not prove the archive matches current HEAD byte-for-byte, its intended retention policy, or whether a release process still consumes it.

## Git history and duplicate-looking root files

At the checked-out commit `df6750e` (`little cat walking around the bar`), the prior commit `1e643f1` introduced `JBar (2).py`, `JWM (2).py`, and `jtheme (2).py`, along with the two archives `jfiles-repaginado.tar.gz` and `jrun.tar.gz`. The current `HEAD` modifies `jcore/JBar.py` and adds `jcore/jcat.py` plus its tests. The current index reported the three “(2)” files as changed/deleted by pre-existing user edits.

Names with a suffix are not automatically runtime modules: normal startup references `jcore/JWM.py`; the main desktop imports `jcore/JBar.py`; theme consumers import `jcore/jtheme.py`. The alternate files are tracked historical/parallel copies in the parent revision but, in the current user working tree, two are deleted and one is modified. This study preserves that working tree and does not infer intent from the suffix.

The popup implementation is now `jcore/jpopup.py` and is tracked in the current checkout. The older “(2)” variants and any archive contents remain historical copies; findings about active behavior refer to current package source unless explicitly identified as historical.

## Reproducible provenance commands

Read-only commands used for this pass:

```sh
git status --short
git log --oneline --all --decorate -12 --name-status
tar -tzf jfiles-repaginado.tar.gz
tar -tzf jrun.tar.gz
tar -tzf jwm-logs.tar.gz
```

No archive was unpacked; no source or project file was changed by the history investigation. Those commands describe the provenance investigation at the time it was conducted; current uncommitted edits are reported by the live Git status, not inferred from that historical snapshot.

## Maintainer questions left open

- Are archives intended as release artifacts, historical snapshots, or temporary backup files?
- Should “(2)” variants be retained as explicit experiments, renamed, or eventually removed? This study makes no recommendation to change them without knowing their intended role.
- Is the current untracked popup implementation intended to become tracked source, remain experimental, or be replaced?
- Does any external release/install workflow consume these archives or the ChessYou 0.2 package?
