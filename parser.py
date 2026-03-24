import re
from dataclasses import dataclass


@dataclass
class MenuItem:
    index: int
    name: str
    description: str
    price: int


def parse_menu(text: str) -> list[MenuItem] | None:
    """Parse a menu message into a list of MenuItems.

    Expected format per item:
        1. Плов
        2 салата
        Цена-40.000

    Returns None if no menu items found.
    """
    lines = [line.strip() for line in text.strip().split("\n") if line.strip()]

    items: list[MenuItem] = []
    i = 0

    while i < len(lines):
        # Look for a numbered line like "1. Плов" or "1.Плов"
        match = re.match(r"^(\d+)\.\s*(.+)$", lines[i])
        if not match:
            i += 1
            continue

        item_index = int(match.group(1))
        food_name = match.group(2).strip()
        description_parts = []
        price = 0

        i += 1
        # Collect description lines and price until next numbered item or end
        while i < len(lines):
            # Check if this is the next numbered item
            if re.match(r"^\d+\.\s*.+$", lines[i]):
                break

            # Check if this line contains a price
            price_match = re.search(r"[Цц]ена\s*[-–—:]?\s*([\d.\s]+)", lines[i], re.IGNORECASE)
            if price_match:
                price_str = price_match.group(1).replace(".", "").replace(" ", "").strip()
                if price_str.isdigit():
                    price = int(price_str)
                i += 1
                continue

            description_parts.append(lines[i])
            i += 1

        items.append(MenuItem(
            index=item_index,
            name=food_name,
            description="\n".join(description_parts),
            price=price,
        ))

    return items if items else None


def extract_supplier(text: str) -> str | None:
    """Extract supplier @username from the menu text."""
    match = re.search(r"@(\w+)", text)
    return match.group(1) if match else None


def looks_like_menu(text: str, has_fixed_price: bool = False) -> bool:
    """Quick check if a message looks like a food menu."""
    if not text:
        return False
    has_numbered = bool(re.search(r"^\d+\.\s*.+", text, re.MULTILINE))
    if not has_numbered:
        return False
    # If group has fixed price, no need for "Цена" in text
    if has_fixed_price:
        return True
    has_price = bool(re.search(r"[Цц]ена", text, re.IGNORECASE))
    return has_price
