from django.db import models


class Commodity(models.Model):
    """
    Standard crop/commodity supported by AgriConnect.
    """

    CODE_CHOICES = [
    # Major field crops
    ("WHEAT", "Wheat / Gandum"),
    ("RICE", "Rice Basmati Super / Chawal"),
    ("RICE_IRRI", "Rice IRRI"),
    ("PADDY_BASMATI", "Paddy Basmati / Dhaan"),
    ("PADDY_IRRI", "Paddy IRRI"),
    ("MAIZE", "Maize / Makai"),
    ("SEED_COTTON", "Seed Cotton / Phutti / Narma"),
    ("COTTON", "Cotton"),
    ("SUGARCANE", "Sugarcane / Ganna"),
    ("POTATO", "Potato Fresh / Aloo"),

    # Oilseeds and pulses
    ("SESAME", "Sesame / Til"),
    ("MUSTARD", "Mustard / Sarson"),
    ("SUNFLOWER", "Sunflower"),
    ("GRAM", "Gram / Chana"),
    ("MOONG", "Moong"),
    ("MASH", "Mash"),
    ("MASOOR", "Masoor"),
    ("BAJRA", "Bajra"),
    ("JOWAR", "Jowar"),
    ("GROUNDNUT", "Groundnut"),

    # Vegetables
    ("ONION", "Onion / Piyaz"),
    ("TOMATO", "Tomato"),
    ("GARLIC", "Garlic / Lehsan"),
    ("GINGER", "Ginger / Adrak"),
    ("GREEN_CHILLI", "Green Chilli"),
    ("CAULIFLOWER", "Cauliflower"),
    ("CABBAGE", "Cabbage"),
    ("PEAS", "Peas"),
    ("CARROT", "Carrot"),
    ("TURNIP", "Turnip"),
    ("BRINJAL", "Brinjal"),
    ("OKRA", "Okra / Bhindi"),
    ("CUCUMBER", "Cucumber"),
    ("PUMPKIN", "Pumpkin"),
    ("BOTTLE_GOURD", "Bottle Gourd"),

    # Fruits
    ("MANGO", "Mango"),
    ("KINNOW", "Kinnow"),
    ("ORANGE", "Orange"),
    ("GUAVA", "Guava"),
    ("BANANA", "Banana"),
    ("APPLE", "Apple"),
    ("DATES", "Dates"),
    ("GRAPES", "Grapes"),
    ("WATERMELON", "Watermelon"),
    ("MELON", "Melon"),
    ("LEMON", "Lemon"),
]

    code = models.CharField(
        max_length=30,
        choices=CODE_CHOICES,
        unique=True,
    )

    name = models.CharField(max_length=100)
    local_name = models.CharField(
        max_length=100,
        blank=True,
    )

    amis_commodity_id = models.PositiveIntegerField(
        unique=True,
        help_text="Commodity ID used by the AMIS website.",
    )

    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} ({self.code})"


class Mandi(models.Model):
    """
    Agricultural wholesale market/mandi.
    """

    name = models.CharField(max_length=150)
    district = models.CharField(
        max_length=150,
        blank=True,
    )
    province = models.CharField(
        max_length=100,
        default="Punjab",
    )

    normalized_name = models.CharField(
        max_length=150,
        unique=True,
    )

    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class MarketPrice(models.Model):
    """
    Daily wholesale price obtained from AMIS.
    Prices are stored using AMIS's original unit.
    """

    SOURCE_CHOICES = [
        ("AMIS", "AMIS Punjab"),
        ("MANUAL", "Manual Entry"),
        ("OTHER", "Other"),
    ]

    commodity = models.ForeignKey(
        Commodity,
        on_delete=models.CASCADE,
        related_name="market_prices",
    )

    mandi = models.ForeignKey(
        Mandi,
        on_delete=models.CASCADE,
        related_name="market_prices",
    )

    price_date = models.DateField()

    minimum_price = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
    )

    maximum_price = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
    )

    average_price = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="FQP or calculated average price.",
    )

    arrival_quantity = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        null=True,
        blank=True,
    )

    price_unit = models.CharField(
        max_length=30,
        default="PKR_PER_100KG",
    )

    source = models.CharField(
        max_length=20,
        choices=SOURCE_CHOICES,
        default="AMIS",
    )

    source_url = models.URLField(
        max_length=500,
        blank=True,
    )

    raw_data = models.JSONField(
        default=dict,
        blank=True,
    )

    scraped_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-price_date", "commodity", "mandi"]

        constraints = [
            models.UniqueConstraint(
                fields=["commodity", "mandi", "price_date", "source"],
                name="unique_market_price_record",
            )
        ]

        indexes = [
            models.Index(
                fields=["commodity", "price_date"],
                name="commodity_date_idx",
            ),
            models.Index(
                fields=["mandi", "price_date"],
                name="mandi_date_idx",
            ),
        ]

    def __str__(self):
        return (
            f"{self.commodity.name} - {self.mandi.name} "
            f"- {self.price_date}"
        )