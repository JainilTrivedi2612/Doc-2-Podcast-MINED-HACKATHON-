"""Human-readable transcript exports; JSON remains the canonical representation."""

import html

from doc2podcast.models import Transcript


def markdown(transcript: Transcript) -> str:
    def escape(text: str) -> str:
        text = html.escape(text, quote=False)
        for symbol in ("\\", "`", "*", "_", "[", "]", "#", "|", ">"):
            text = text.replace(symbol, "\\" + symbol)
        return text

    speakers = {speaker.id: speaker.name for speaker in transcript.speakers}
    lines = [
        f"# {escape(transcript.config.title)}",
        "",
        "Synthetic presenters discussing the paper; they are not its authors.",
        "Review status: needs human review. Automated checks do not approve factual accuracy.",
        "",
        f"Spoken words: {transcript.word_count}. Estimated speaking time: "
        f"{transcript.estimated_minutes} minutes (not measured audio).",
        "",
        f"Source: {escape(transcript.paper.filename)}. SHA-256: `{transcript.paper.sha256}`.",
        f"Provider/model: {escape(transcript.provider)} / {escape(transcript.model)}.",
        "",
    ]
    for segment in transcript.segments:
        lines.extend([f"## {escape(segment.title)}", ""])
        for turn in segment.turns:
            citations = " ".join(f"[{claim_id}](#{claim_id})" for claim_id in turn.claim_ids)
            lines.extend(
                [
                    f"**{escape(speakers[turn.speaker_id])}:** "
                    f"{escape(turn.text).replace(chr(10), ' ')} {citations}",
                    "",
                ]
            )
    sources = {chunk.id: chunk for chunk in transcript.paper.chunks}
    lines.extend(
        [
            "## Source evidence",
            "",
            "Quotes are checked against extracted text. Citations do not prove factual entailment.",
            "",
        ]
    )
    cited = {
        claim_id
        for segment in transcript.segments
        for turn in segment.turns
        for claim_id in turn.claim_ids
    }
    for claim in transcript.claims:
        if claim.id not in cited:
            continue
        source = sources[claim.source_id]
        lines.extend(
            [
                f"### {claim.id}",
                "",
                f"Page {source.page}; {escape(source.section)}; chunk `{source.id}`.",
                "",
                escape(claim.text),
                "",
                f"> {escape(claim.quote).replace(chr(10), ' ')}",
                "",
            ]
        )
    lines.extend(["## Review notes", ""])
    lines.extend(f"- {escape(warning)}" for warning in transcript.warnings)
    return "\n".join(lines) + "\n"
