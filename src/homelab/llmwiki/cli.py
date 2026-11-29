from __future__ import annotations

import json
from pathlib import Path

import typer

from homelab.llmwiki.dataset import WikiDataset
from homelab.llmwiki.index import WikiIndex
from homelab.llmwiki.models import WikiConfig
from homelab.llmwiki.transform import chunk_page, extract_metadata

app = typer.Typer(help="llmwiki – Wiki indexing, datasets, and transforms for LLM content")

index_app = typer.Typer(help="Build and search the wiki index")
app.add_typer(index_app, name="index")

dataset_app = typer.Typer(help="Export/import wiki content as datasets")
app.add_typer(dataset_app, name="dataset")

transform_app = typer.Typer(help="Transform wiki content (chunk, extract metadata)")
app.add_typer(transform_app, name="transform")


# ------------------------------------------------------------------
# index build
# ------------------------------------------------------------------

@index_app.command("build")
def index_build(
    source: str = typer.Option("wiki", "--source", "-s", help="Source directory of wiki pages"),
    index_dir: str = typer.Option(".cache/llmwiki/index", "--index-dir", "-i", help="Output directory for the index"),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Show indexed pages"),
) -> None:
    config = WikiConfig(source_dir=source, index_dir=index_dir)
    idx = WikiIndex(config)
    entries = idx.build(source)
    idx.save()

    typer.echo(f"Indexed {len(entries)} pages from {source}")
    if verbose:
        for e in entries:
            typer.echo(f"  • {e.page_path}  ({e.word_count} words, {len(e.tags)} tags)")


# ------------------------------------------------------------------
# index search
# ------------------------------------------------------------------

@index_app.command("search")
def index_search(
    query: str = typer.Argument(..., help="Search query"),
    index_dir: str = typer.Option(".cache/llmwiki/index", "--index-dir", "-i", help="Index directory"),
    max_results: int = typer.Option(10, "--max", "-m", help="Maximum results"),
) -> None:
    config = WikiConfig(index_dir=index_dir)
    idx = WikiIndex(config)
    count = idx.load(index_dir)

    if count == 0:
        typer.echo("No index found. Run `llmwiki index build` first.")
        raise typer.Exit(1)

    results = idx.search(query)[:max_results]
    if not results:
        typer.echo(f"No results for '{query}'")
        raise typer.Exit(0)

    typer.echo(f"Found {len(results)} result(s) for '{query}':\n")
    for r in results:
        typer.echo(f"  {r.page_path}")
        typer.echo(f"    Title: {r.title}")
        typer.echo(f"    Summary: {r.summary[:120]}...")
        typer.echo(f"    Tags: {', '.join(r.tags) if r.tags else '—'}")
        typer.echo()


# ------------------------------------------------------------------
# index list
# ------------------------------------------------------------------

@index_app.command("list")
def index_list(
    index_dir: str = typer.Option(".cache/llmwiki/index", "--index-dir", "-i", help="Index directory"),
    json_output: bool = typer.Option(False, "--json", "-j", help="JSON output"),
) -> None:
    config = WikiConfig(index_dir=index_dir)
    idx = WikiIndex(config)
    count = idx.load(index_dir)

    if count == 0:
        typer.echo("No index found. Run `llmwiki index build` first.")
        raise typer.Exit(1)

    entries = idx.list_pages()
    if json_output:
        data = [
            {
                "page_path": e.page_path,
                "title": e.title,
                "slug": e.slug,
                "word_count": e.word_count,
                "tags": e.tags,
                "updated_at": e.updated_at,
            }
            for e in entries
        ]
        typer.echo(json.dumps(data, indent=2, ensure_ascii=False))
    else:
        typer.echo(f"Index: {count} page(s)\n")
        for e in entries:
            tag_str = f" [{', '.join(e.tags)}]" if e.tags else ""
            typer.echo(f"  {e.page_path}{tag_str}")


# ------------------------------------------------------------------
# dataset export
# ------------------------------------------------------------------

@dataset_app.command("export")
def dataset_export(
    source: str = typer.Option("wiki", "--source", "-s", help="Source directory of wiki pages"),
    dataset_name: str = typer.Option("llmwiki", "--dataset", "-d", help="Dataset name"),
    fmt: str = typer.Option("delta", "--format", "-f", help="Dataset format (delta, binary)"),
    branch: str | None = typer.Option(None, "--branch", "-b", help="Dataset branch"),
) -> None:
    config = WikiConfig(source_dir=source, dataset_name=dataset_name)
    wds = WikiDataset(config)
    pages = wds.load_pages_from_source(source)
    wds.export_dataset(pages, dataset_name=dataset_name, branch=branch, fmt=fmt)

    typer.echo(f"Exported {len(pages)} pages to dataset '{dataset_name}' (format={fmt})")


# ------------------------------------------------------------------
# dataset import
# ------------------------------------------------------------------

@dataset_app.command("import")
def dataset_import(
    dataset_name: str = typer.Option("llmwiki", "--dataset", "-d", help="Dataset name"),
    fmt: str = typer.Option("delta", "--format", "-f", help="Dataset format"),
    branch: str | None = typer.Option(None, "--branch", "-b", help="Dataset branch"),
    output: str = typer.Option("wiki_imported", "--output", "-o", help="Output directory"),
) -> None:
    wds = WikiDataset()
    pages = wds.import_dataset(dataset_name=dataset_name, branch=branch, fmt=fmt)

    out_dir = Path(output)
    out_dir.mkdir(parents=True, exist_ok=True)

    for page in pages:
        file_path = out_dir / page.path
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_text(page.content, encoding="utf-8")

    typer.echo(f"Imported {len(pages)} pages from dataset '{dataset_name}' to {out_dir}")


# ------------------------------------------------------------------
# transform chunk
# ------------------------------------------------------------------

@transform_app.command("chunk")
def transform_chunk(
    source: str = typer.Option("wiki", "--source", "-s", help="Source directory of wiki pages"),
    chunk_size: int = typer.Option(512, "--size", help="Target chunk size in words"),
    chunk_overlap: int = typer.Option(64, "--overlap", help="Overlap between chunks in words"),
    json_output: bool = typer.Option(False, "--json", "-j", help="JSON output"),
) -> None:
    config = WikiConfig(source_dir=source, chunk_size=chunk_size, chunk_overlap=chunk_overlap)
    idx = WikiIndex(config)
    entries = idx.build(source)

    total_chunks = 0
    for entry in entries:
        page = idx._load_page(Path(config.source_dir) / entry.page_path, Path(config.source_dir))
        chunks = chunk_page(page, chunk_size=chunk_size, chunk_overlap=chunk_overlap)
        total_chunks += len(chunks)

        if json_output:
            data = [
                {
                    "page_path": c.page_path,
                    "chunk_index": c.chunk_index,
                    "heading": c.heading,
                    "token_estimate": c.token_estimate,
                    "content": c.content,
                }
                for c in chunks
            ]
            typer.echo(json.dumps(data, indent=2, ensure_ascii=False))
        else:
            typer.echo(f"  {entry.page_path}: {len(chunks)} chunks")

    typer.echo(f"\nTotal: {total_chunks} chunks from {len(entries)} pages")


# ------------------------------------------------------------------
# transform metadata
# ------------------------------------------------------------------

@transform_app.command("metadata")
def transform_metadata(
    source: str = typer.Option("wiki", "--source", "-s", help="Source directory of wiki pages"),
    json_output: bool = typer.Option(False, "--json", "-j", help="JSON output"),
) -> None:
    config = WikiConfig(source_dir=source)
    idx = WikiIndex(config)
    entries = idx.build(source)

    all_meta = []
    for entry in entries:
        page = idx._load_page(Path(config.source_dir) / entry.page_path, Path(config.source_dir))
        meta = extract_metadata(page.content)
        meta["_page"] = entry.page_path
        meta["_title"] = entry.title
        all_meta.append(meta)

    if json_output:
        typer.echo(json.dumps(all_meta, indent=2, ensure_ascii=False))
    else:
        typer.echo(f"Metadata for {len(all_meta)} page(s):\n")
        for m in all_meta:
            h1 = m.get("heading_h1", m.get("_title", "—"))
            links = m.get("link_count", 0)
            code = m.get("code_block_count", 0)
            fm = "Y" if m.get("_has_frontmatter") else "N"
            typer.echo(f"  {m['_page']}")
            typer.echo(f"    H1: {h1}  |  Links: {links}  |  Code blocks: {code}  |  Frontmatter: {fm}")


# ------------------------------------------------------------------
# info
# ------------------------------------------------------------------

@app.command()
def info(
    source: str = typer.Option("wiki", "--source", "-s", help="Source directory"),
) -> None:
    config = WikiConfig(source_dir=source)
    idx = WikiIndex(config)
    entries = idx.build(source)

    total_words = sum(e.word_count for e in entries)
    total_tags = len({t for e in entries for t in e.tags})

    typer.echo(f"llmwiki — {config.source_dir}")
    typer.echo(f"  Pages: {len(entries)}")
    typer.echo(f"  Total words: {total_words}")
    typer.echo(f"  Unique tags: {total_tags}")
    typer.echo(f"  Extensions: {', '.join(sorted(config.content_extensions))}")


if __name__ == "__main__":
    app()