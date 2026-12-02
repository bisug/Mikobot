"""Shared Kurigram InputRichMessage builders for structured cards and lists."""

from __future__ import annotations

from datetime import UTC, datetime

from pyrogram.types import (
    InputMediaPhoto,
    InputRichBlockBlockQuotation,
    InputRichBlockButtons,
    InputRichBlockDetails,
    InputRichBlockDivider,
    InputRichBlockExpandableBlockQuotation,
    InputRichBlockFooter,
    InputRichBlockList,
    InputRichBlockListItem,
    InputRichBlockParagraph,
    InputRichBlockPhoto,
    InputRichBlockSectionHeading,
    InputRichBlockTable,
    InputRichMessage,
    RichBlockCaption,
    RichBlockTableCell,
    RichMessageButton,
    RichTextBold,
    RichTextCode,
    RichTextDateTime,
    RichTextItalic,
)

from Mikobot import BOT_NAME


def table_row(label: str, value) -> list[RichBlockTableCell]:
    """Return a 2-column key/value row with a bold header cell."""
    return [
        RichBlockTableCell(text=RichTextBold(label), is_header=True, align="left"),
        RichBlockTableCell(text=value, align="left"),
    ]


def rich_quote_block(text: str, label: str):
    """Build a block quotation, collapsing long or multi-line quotes."""
    if len(text) > 200 or text.count("\n") >= 4:
        return InputRichBlockExpandableBlockQuotation(
            text=text,
            credit=RichTextItalic(f"{label} (tap to expand)"),
        )
    return InputRichBlockBlockQuotation(
        blocks=[InputRichBlockParagraph(text=text)],
        credit=RichTextItalic(label),
    )


def rich_details_list(
    summary: str,
    items: list,
    *,
    is_open: bool = False,
) -> InputRichBlockDetails:
    """Wrap list items inside a collapsible InputRichBlockDetails block."""
    return InputRichBlockDetails(
        summary=RichTextBold(summary),
        blocks=[
            InputRichBlockList(
                items=[
                    InputRichBlockListItem(blocks=[InputRichBlockParagraph(text=item)])
                    for item in items
                ]
            )
        ],
        is_open=is_open,
    )


def build_rich_card(
    title: str,
    *,
    rows: list[tuple[str, object]] | None = None,
    quote: tuple[str, str] | None = None,
    details: list[tuple[str, list, bool]] | None = None,
    buttons: list[RichMessageButton] | None = None,
    photo_path: str | None = None,
    photo_caption: str | None = None,
    heading_size: int = 2,
    footer: bool = True,
) -> InputRichMessage:
    """Assemble a clean InputRichMessage card from common structured pieces."""
    blocks: list = []

    if photo_path:
        caption = (
            RichBlockCaption(text=RichTextItalic(photo_caption))
            if photo_caption
            else None
        )
        blocks.append(
            InputRichBlockPhoto(
                photo=InputMediaPhoto(media=photo_path),
                caption=caption,
            )
        )

    blocks.append(
        InputRichBlockSectionHeading(text=RichTextBold(title), size=heading_size)
    )

    if rows:
        blocks.append(
            InputRichBlockTable(
                cells=[table_row(label, value) for label, value in rows],
                is_bordered=True,
                is_striped=True,
                is_compact=True,
            )
        )

    if quote:
        label, body = quote
        if rows:
            blocks.append(InputRichBlockDivider())
        blocks.append(rich_quote_block(body, label))

    for summary, items, is_open in details or ():
        if items:
            blocks.append(rich_details_list(summary, items, is_open=is_open))

    if buttons:
        blocks.append(InputRichBlockButtons(buttons=buttons, align="center"))

    if footer:
        now = datetime.now(UTC)
        blocks.append(
            InputRichBlockFooter(
                text=[
                    RichTextItalic(f"{BOT_NAME} • "),
                    RichTextDateTime(
                        now.strftime("%Y-%m-%d %H:%M UTC"),
                        date=now,
                        date_time_format="dt",
                    ),
                ]
            )
        )

    return InputRichMessage(blocks=blocks)


def code_list_items(values: list[str], prefix: str = "") -> list:
    """Format short strings into RichTextCode list items."""
    return [RichTextCode(f"{prefix}{v}") for v in values]
