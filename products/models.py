from django.db import models
from accounts.models import UserProfile
import uuid


class Product(models.Model):
    profile = models.ForeignKey(UserProfile, on_delete=models.CASCADE, related_name='products')
    title = models.CharField(max_length=200)
    description = models.TextField()
    price = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    file = models.FileField(upload_to='products/')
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
        return self.title

    def is_free(self):
        return self.price == 0

    def price_in_cents(self):
        return int(self.price * 100)

    def total_revenue(self):
        from django.db.models import Sum
        result = self.orders.filter(is_paid=True).aggregate(
            total=Sum('amount_paid')
        )
        return result['total'] or 0

    def sales_count(self):
        return self.orders.filter(is_paid=True).count()


class Order(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='orders')
    buyer_email = models.EmailField()
    buyer_name = models.CharField(max_length=200)
    amount_paid = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    stripe_session_id = models.CharField(max_length=300, blank=True)
    is_paid = models.BooleanField(default=False)
    download_token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    download_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Order'
        verbose_name_plural = 'Orders'

    def __str__(self):
        return f"Order #{self.pk} — {self.product.title} by {self.buyer_email}"
