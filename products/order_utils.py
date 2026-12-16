from collections import OrderedDict
import re

from django.core.exceptions import ValidationError
from django.db import transaction

from .models import Order, OrderItem, ProductOption


def parse_lines(request, product):
    if not product.is_physical():
        return [('', '', 1)]

    color_options = list(product.options.filter(kind=ProductOption.Kind.COLOR))
    size_options = list(product.options.filter(kind=ProductOption.Kind.SIZE))
    colors = {option.label for option in color_options}
    sizes = {option.label for option in size_options}
    color_values = request.POST.getlist('line_color')
    size_values = request.POST.getlist('line_size')
    quantity_values = request.POST.getlist('line_qty')

    if not color_values and not size_values and not quantity_values and not colors and not sizes:
        return [('', '', 1)]
    if not (len(color_values) == len(size_values) == len(quantity_values)):
        raise ValueError('Choose an option and quantity for each item.')
    if len(quantity_values) > 100:
        raise ValueError('An order cannot contain more than 100 option rows.')

    merged = OrderedDict()
    for color, size, raw_quantity in zip(color_values, size_values, quantity_values):
        color, size = color.strip(), size.strip()
        try:
            quantity = int(raw_quantity)
        except (TypeError, ValueError):
            raise ValueError('Enter a valid quantity for each item.') from None
        if quantity < 1:
            raise ValueError('Each item quantity must be at least 1.')
        if color and color not in colors:
            raise ValueError('Choose a valid color.')
        if size and size not in sizes:
            raise ValueError('Choose a valid size.')
        if colors and not color:
            raise ValueError('Choose a color for this product.')
        if sizes and not size:
            raise ValueError('Choose a size for this product.')
        key = (color, size)
        merged[key] = merged.get(key, 0) + quantity

    if not merged:
        if colors or sizes:
            raise ValueError('Add at least one product option.')
        merged[('', '')] = 1

    total_quantity = sum(merged.values())
    if product.inventory_count is not None and total_quantity > product.inventory_count:
        raise ValueError('Not enough stock.')

    for options, labels in ((color_options, 0), (size_options, 1)):
        demand = {}
        for choice, quantity in merged.items():
            label = choice[labels]
            if label:
                demand[label] = demand.get(label, 0) + quantity
        for option in options:
            if option.stock is not None and demand.get(option.label, 0) > option.stock:
                raise ValueError(f'Not enough stock for {option.label}.')

    return [(color, size, quantity) for (color, size), quantity in merged.items()]


def save_order_items(order, product, lines):
    order.items.all().delete()
    OrderItem.objects.bulk_create([
        OrderItem(
            order=order,
            product=product,
            color=color,
            size=size,
            quantity=quantity,
            unit_price=product.price,
        )
        for color, size, quantity in lines
    ])


def create_order_with_items(product, lines, **order_fields):
    buyer = order_fields.pop('buyer', None)
    with transaction.atomic():
        order = Order.objects.create(product=product, buyer=buyer, **order_fields)
        save_order_items(order, product, lines)
    return order


def save_product_options(product, post_data):
    if post_data.get('options_form') != '1':
        return

    color_labels = post_data.getlist('color_label')
    color_hexes = post_data.getlist('color_hex')
    size_labels = post_data.getlist('size_label')
    if len(color_labels) > 100 or len(size_labels) > 100:
        raise ValidationError('A product can have up to 100 values per option type.')

    for label in color_labels + size_labels:
        if not label.strip() or len(label.strip()) > 60:
            raise ValidationError('Product option labels must be between 1 and 60 characters.')
    for color_hex in color_hexes:
        if color_hex.strip() and not re.fullmatch(r'#[0-9a-fA-F]{6}', color_hex.strip()):
            raise ValidationError('Color values must be valid six-digit hex colors.')

    existing = {
        (option.kind, option.label.casefold()): option
        for option in product.options.all()
    }
    submitted = set()

    for kind, labels in (
        (ProductOption.Kind.COLOR, color_labels),
        (ProductOption.Kind.SIZE, size_labels),
    ):
        seen = set()
        for position, raw_label in enumerate(labels):
            label = raw_label.strip()
            normalized = label.casefold()
            if normalized in seen:
                continue
            seen.add(normalized)
            submitted.add((kind, normalized))
            option = existing.get((kind, normalized))
            if option is None:
                option = ProductOption(product=product, kind=kind, label=label)
            option.position = position
            if kind == ProductOption.Kind.COLOR:
                color_hex = color_hexes[position].strip() if position < len(color_hexes) else ''
                option.color_hex = color_hex.lower()
            option.save()

    for option in product.options.all():
        if (option.kind, option.label.casefold()) not in submitted:
            option.delete()
