import uuid
import json
from django.db import models
from django.db.models import Avg, Sum
from accounts.models import UserProfile


class Product(models.Model):
    PRODUCT_TYPES = [
        ('digital', 'Digital Download'),
        ('physical', 'Physical Product'),
    ]

    profile = models.ForeignKey(UserProfile, on_delete=models.CASCADE, related_name='products')
    title = models.CharField(max_length=200)
    description = models.TextField()
    product_type = models.CharField(max_length=20, choices=PRODUCT_TYPES, default='digital')
    price = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    shipping_fee = models.DecimalField(max_digits=10, decimal_places=2, default=0.00, help_text="Shipping cost for physical items")
    inventory_count = models.IntegerField(default=100, blank=True, null=True, help_text="Available stock")
    file = models.FileField(upload_to='products/', blank=True, null=True, help_text="Downloadable file for digital products")
    thumbnail = models.ImageField(upload_to='thumbnails/', blank=True, null=True)
    is_active = models.BooleanField(default=True)
    download_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Product'
        verbose_name_plural = 'Products'

    def __str__(self):
        return f"{self.title} ({self.get_product_type_display()})"

    def is_free(self):
        return self.price == 0

    def is_physical(self):
        return self.product_type == 'physical'

    def total_price_with_shipping(self):
        if self.is_physical():
            return self.price + self.shipping_fee
        return self.price

    def price_in_cents(self):
        return int(self.total_price_with_shipping() * 100)

    def total_revenue(self):
        result = self.orders.filter(is_paid=True).aggregate(total=Sum('amount_paid'))
        return result['total'] or 0

    def sales_count(self):
        return self.orders.filter(is_paid=True).count()

    def average_rating(self):
        avg = self.reviews.aggregate(avg=Avg('rating'))['avg']
        return round(avg, 1) if avg else 0.0

    def review_count(self):
        return self.reviews.count()

    def rating_breakdown(self):
        total = self.review_count()
        if not total:
            return {s: {'count': 0, 'pct': 0} for s in range(5, 0, -1)}
        breakdown = {}
        for star in range(5, 0, -1):
            cnt = self.reviews.filter(rating=star).count()
            breakdown[star] = {
                'count': cnt,
                'pct': int((cnt / total) * 100)
            }
        return breakdown


class Order(models.Model):
    FULFILLMENT_CHOICES = [
        ('unfulfilled', 'Unfulfilled'),
        ('processing', 'Processing'),
        ('shipped', 'Shipped'),
        ('delivered', 'Delivered'),
    ]

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='orders')
    buyer_email = models.EmailField()
    buyer_name = models.CharField(max_length=200)
    amount_paid = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    stripe_session_id = models.CharField(max_length=300, blank=True)
    is_paid = models.BooleanField(default=False)
    download_token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    download_count = models.PositiveIntegerField(default=0)

    # Shipping information for physical products
    shipping_address = models.TextField(blank=True)
    shipping_city = models.CharField(max_length=100, blank=True)
    shipping_state = models.CharField(max_length=100, blank=True)
    shipping_zip = models.CharField(max_length=20, blank=True)
    shipping_country = models.CharField(max_length=100, blank=True, default='US')
    fulfillment_status = models.CharField(max_length=20, choices=FULFILLMENT_CHOICES, default='unfulfilled')
    tracking_number = models.CharField(max_length=100, blank=True)
    tracking_carrier = models.CharField(max_length=50, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Order'
        verbose_name_plural = 'Orders'

    def __str__(self):
        return f"Order #{self.pk} — {self.product.title} by {self.buyer_email}"

    def invoice_number(self):
        return f"INV-{self.created_at.strftime('%Y%m')}-{self.id:04d}"

    def is_physical(self):
        return self.product.is_physical()


class Review(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='reviews')
    order = models.ForeignKey(Order, on_delete=models.SET_NULL, null=True, blank=True, related_name='reviews')
    reviewer_name = models.CharField(max_length=150)
    reviewer_email = models.EmailField()
    rating = models.PositiveSmallIntegerField(default=5, choices=[(i, str(i)) for i in range(1, 6)])
    title = models.CharField(max_length=200, blank=True)
    comment = models.TextField()
    is_verified_purchase = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Review'
        verbose_name_plural = 'Reviews'

    def __str__(self):
        return f"{self.rating}★ Review for {self.product.title} by {self.reviewer_name}"


class CustomInvoice(models.Model):
    STATUS_CHOICES = [
        ('draft', 'Draft'),
        ('sent', 'Sent'),
        ('paid', 'Paid'),
        ('cancelled', 'Cancelled'),
    ]

    seller = models.ForeignKey(UserProfile, on_delete=models.CASCADE, related_name='custom_invoices')
    invoice_number = models.CharField(max_length=50)
    issue_date = models.DateField()
    due_date = models.DateField()

    seller_name = models.CharField(max_length=200)
    seller_email = models.EmailField()
    seller_address = models.TextField(blank=True)
    seller_tax_id = models.CharField(max_length=100, blank=True)

    client_name = models.CharField(max_length=200)
    client_email = models.EmailField()
    client_address = models.TextField(blank=True)
    client_company = models.CharField(max_length=200, blank=True)

    items_json = models.TextField(default='[]', help_text="JSON array of line items")
    subtotal = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    tax_rate = models.DecimalField(max_digits=5, decimal_places=2, default=0.00)
    tax_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    discount_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    total_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    currency = models.CharField(max_length=10, default='USD')
    notes = models.TextField(blank=True)
    payment_terms = models.CharField(max_length=200, blank=True, default='Due on receipt')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='paid')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Custom Invoice'
        verbose_name_plural = 'Custom Invoices'

    def __str__(self):
        return f"{self.invoice_number} - {self.client_name} (${self.total_amount})"

    def parsed_items(self):
        try:
            return json.loads(self.items_json)
        except Exception:
            return []
