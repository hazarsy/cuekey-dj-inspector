"""CueKey DJ Inspector command-line interface."""

from __future__ import annotations

import json
from pathlib import Path

import click
from rich.console import Console
from rich.panel import Panel
from rich.progress import BarColumn, Progress, SpinnerColumn, TextColumn, TimeElapsedColumn
from rich.table import Table

from cuekey import __version__
from cuekey.audio import is_supported

console = Console()

NOTATIONS = ("camelot", "standard", "openkey")
MODES = ("auto", "track", "loop")
FIX_ACTIONS = ("trim_silence", "convert_cbr", "convert_wav", "trim_loop_bars")


def _collect_audio_files(paths: tuple[Path, ...]) -> list[Path]:
    files: list[Path] = []
    for path in paths:
        if path.is_dir():
            files.extend(p for p in sorted(path.rglob("*")) if p.is_file() and is_supported(p))
        elif path.is_file() and is_supported(path):
            files.append(path)
    return files


def _progress() -> Progress:
    return Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TextColumn("{task.completed}/{task.total}"),
        TimeElapsedColumn(),
        console=console,
    )


@click.group()
@click.version_option(version=__version__, prog_name="cuekey")
def main() -> None:
    """CueKey DJ Track & Loop Inspector: BPM, drift, loop check, key, LUFS, and Turkish DJ coaching."""


@main.command()
@click.argument("paths", nargs=-1, required=True, type=click.Path(exists=True, path_type=Path))
@click.option("--notation", type=click.Choice(NOTATIONS), default="camelot", show_default=True)
@click.option("--mode", type=click.Choice(MODES), default="auto", show_default=True, help="Analysis mode: auto, track, or loop.")
@click.option("--coach", is_flag=True, help="Print detailed Turkish DJ coaching feedback cards for each file.")
@click.option("--tags", is_flag=True, help="Write results into the audio file tags.")
@click.option("--json", "as_json", is_flag=True, help="Output JSON instead of a table.")
@click.option("--no-cues", is_flag=True, help="Skip cue point detection (faster).")
@click.option("-j", "--jobs", type=int, default=None, help="Parallel workers (default: CPU cores - 2).")
@click.option("--no-cache", is_flag=True, help="Ignore cached results and re-analyze everything.")
def analyze(
    paths: tuple[Path, ...],
    notation: str,
    mode: str,
    coach: bool,
    tags: bool,
    as_json: bool,
    no_cues: bool,
    jobs: int | None,
    no_cache: bool,
) -> None:
    """Analyze audio files or folders with DJ readiness diagnostics."""
    from cuekey.analyzer import analyze_many
    from cuekey.tagging import write_tags

    files = _collect_audio_files(paths)
    if not files:
        raise click.ClickException("no supported audio files found")

    by_path = {}
    errors: list[tuple[Path, str]] = []
    with _progress() as progress:
        task = progress.add_task("Analyzing", total=len(files))

        def on_result(path, analysis, error) -> None:
            if error is not None:
                errors.append((path, str(error)))
            else:
                if tags:
                    try:
                        write_tags(path, analysis, notation=notation)
                    except Exception as tag_error:
                        errors.append((path, f"tag write failed: {tag_error}"))
                by_path[path] = analysis
            progress.update(task, description=f"Analyzed {path.name[:40]}")
            progress.advance(task)

        analyze_many(
            files,
            on_result,
            with_cues=not no_cues,
            max_workers=jobs,
            use_cache=not no_cache,
            mode=mode,
        )

    results = [by_path[f] for f in files if f in by_path]

    if as_json:
        click.echo(json.dumps([r.to_dict(notation) for r in results], indent=2, ensure_ascii=False))
    else:
        table = Table(title=f"CueKey DJ Inspector ({len(results)} tracks)")
        table.add_column("Track", max_width=36)
        table.add_column("Type", justify="center")
        table.add_column("Key", justify="center")
        table.add_column("BPM (Raw)", justify="right")
        table.add_column("Drift", justify="center")
        table.add_column("LUFS", justify="right")
        table.add_column("Quality", justify="center")
        table.add_column("Score", justify="center")
        for r in results:
            bpm_raw = r.rhythm.bpm_raw if r.rhythm else r.bpm
            bpm_cell = f"{r.bpm:g}" if abs(bpm_raw - r.bpm) < 0.05 else f"{r.bpm:g} ({bpm_raw:.2f})"
            drift_cell = (
                "[green]Sabit[/green]"
                if (r.rhythm is None or r.rhythm.is_steady_tempo)
                else f"[red]±{r.rhythm.drift_bpm_range:.1f}[/red]"
            )
            lufs_cell = (
                f"{r.quality.integrated_lufs:.1f}"
                if (r.quality and r.quality.integrated_lufs is not None)
                else "-"
            )
            qual_cell = (
                f"{r.quality.format_name} {r.quality.bitrate_mode}"
                if r.quality
                else "-"
            )
            kind_cell = (
                f"Loop ({r.loop.nearest_clean_bars}B)"
                if (r.loop and r.loop.is_loop_candidate)
                else "Track"
            )
            score_cell = "-"
            if r.feedback:
                color = {"ok": "green", "warn": "yellow", "bad": "red"}.get(r.feedback.overall_status, "white")
                score_cell = f"[{color}]{r.feedback.readiness_score}/100[/{color}]"
            table.add_row(
                r.path.name,
                kind_cell,
                r.key.key.notation(notation),
                bpm_cell,
                drift_cell,
                lufs_cell,
                qual_cell,
                score_cell,
            )
        console.print(table)

        if coach:
            for r in results:
                if not r.feedback:
                    continue
                lines = [f"[bold]{r.feedback.difficulty_badge}[/bold] — {r.feedback.summary_tr}", ""]
                for item in r.feedback.items:
                    icon = {"ok": "[green]✅[/green]", "warn": "[yellow]⚠️[/yellow]", "bad": "[red]❌[/red]"}.get(
                        item.status, "•"
                    )
                    lines.append(f"{icon} [bold]{item.title}:[/bold] {item.message}")
                console.print(Panel("\n".join(lines), title=f"{r.path.name} ({r.feedback.readiness_score}/100)"))

    for file, message in errors:
        console.print(f"[red]error:[/red] {file.name}: {message}")
    if tags and results:
        console.print(f"[green]Tags written to {len(results)} files.[/green]")


@main.command()
@click.argument("audio_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.argument("action", type=click.Choice(FIX_ACTIONS))
@click.option("-o", "--output-dir", type=click.Path(file_okay=False, path_type=Path), default=None)
def fix(audio_file: Path, action: str, output_dir: Path | None) -> None:
    """Apply a safe one-click DJ preparation fix (creates a new file, never overwrites)."""
    from cuekey.analyzer import analyze_file
    from cuekey.prep import apply_fix

    analysis = analyze_file(audio_file) if action == "trim_loop_bars" else None
    out = apply_fix(audio_file, action, analysis=analysis, output_dir=output_dir)
    console.print(f"[green]Prepared file created:[/green] {out}")


@main.command()
@click.option("--host", default="127.0.0.1", show_default=True)
@click.option("--port", type=int, default=8765, show_default=True)
@click.option("--no-browser", is_flag=True, help="Do not auto-open the web browser.")
def web(host: str, port: int, no_browser: bool) -> None:
    """Launch the local DJ Track & Loop Inspector web app."""
    from cuekey.server import run_server

    run_server(host=host, port=port, open_browser=not no_browser)


@main.command()
@click.argument("collection_xml", type=click.Path(exists=True, path_type=Path))
@click.option("-o", "--output", type=click.Path(path_type=Path), required=True, help="Enriched XML output path.")
@click.option("--playlist", default=None, help="Only analyze tracks in this playlist.")
@click.option("--notation", type=click.Choice(NOTATIONS), default="camelot", show_default=True)
@click.option("--hot-cues", is_flag=True, help="Also write cues as hot cues A-H (default: memory cues only).")
@click.option(
    "--replace-cues", is_flag=True,
    help="Regenerate all cues, discarding existing ones (default: existing cues are preserved).",
)
@click.option("--tags", is_flag=True, help="Also write results into the audio file tags.")
@click.option("--limit", type=int, default=None, help="Stop after N tracks (for a quick trial run).")
@click.option("-j", "--jobs", type=int, default=None, help="Parallel workers (default: CPU cores - 2).")
@click.option("--no-cache", is_flag=True, help="Ignore cached results and re-analyze everything.")
def rekordbox(
    collection_xml: Path,
    output: Path,
    playlist: str | None,
    notation: str,
    hot_cues: bool,
    replace_cues: bool,
    tags: bool,
    limit: int | None,
    jobs: int | None,
    no_cache: bool,
) -> None:
    """Enrich a rekordbox XML collection with key, BPM, energy and cues."""
    from cuekey.rekordbox import RekordboxCollection, enrich_collection
    from cuekey.tagging import write_tags

    total = len(RekordboxCollection.load(collection_xml).tracks_in_playlist(playlist))
    if limit is not None:
        total = min(total, limit)

    with _progress() as progress:
        task = progress.add_task("Analyzing collection", total=total)

        def on_track(track, analysis, error) -> None:
            if error is not None:
                console.print(f"[red]error:[/red] {track.name}: {error}")
                progress.advance(task)
                return
            if tags and analysis is not None:
                try:
                    write_tags(analysis.path, analysis, notation=notation)
                except Exception as tag_error:
                    console.print(f"[red]tag error:[/red] {track.name}: {tag_error}")
            progress.update(task, description=f"Analyzed {track.name[:40]}")
            progress.advance(task)

        count = enrich_collection(
            collection_xml,
            output,
            playlist=playlist,
            notation=notation,
            hot_cues=hot_cues,
            replace_cues=replace_cues,
            limit=limit,
            on_track=on_track,
            max_workers=jobs,
            use_cache=not no_cache,
        )

    console.print(f"[green]{count} tracks analyzed → {output}[/green]")
    console.print("Import it in rekordbox: Preferences → Advanced → Database → rekordbox xml")


if __name__ == "__main__":
    main()
