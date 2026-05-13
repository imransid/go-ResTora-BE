# tenants/models.py
import secrets
import hashlib
import uuid
from django.db import models


# ─────────────────────────────────────────────────────────────────────
# Level 1: COMPANY
# The parent business — the actual paying customer.
# Example: "KFC Corporation", "Yalla Shisha LLC"
# One Company can own many Restaurants (branches).
# ─────────────────────────────────────────────────────────────────────
class Company(models.Model):
    """The parent business. One Company has many Restaurants.

    This is who you BILL. KFC Corporation pays you once, not per branch.
    If a Company is deactivated, all its Restaurants and Terminals stop working.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=200, help_text="e.g. 'KFC Corporation'")
    slug = models.SlugField(unique=True, help_text="Used in URLs, e.g. 'kfc'")
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name_plural = "Companies"  # Django Admin: avoids "Companys"

    def __str__(self):
        return self.name


# ─────────────────────────────────────────────────────────────────────
# Level 2: RESTAURANT
# An individual branch. Belongs to one Company. Has many Terminals.
# Example: "KFC Dubai Mall", "KFC Marina" — both belong to "KFC Corporation"
# ─────────────────────────────────────────────────────────────────────
class Restaurant(models.Model):
    """A branch / physical location. Belongs to one Company."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    # ← The link UPWARDS to Company.
    # related_name="restaurants" means you can do: kfc.restaurants.all()
    company = models.ForeignKey(
        Company, on_delete=models.CASCADE, related_name="restaurants"
    )

    name = models.CharField(max_length=200, help_text="e.g. 'Dubai Mall', 'Marina'")
    slug = models.SlugField(unique=True, help_text="Used in URLs, e.g. 'kfc-marina'")

    # Optional: physical location info (useful for receipts, maps, etc.)
    address = models.CharField(max_length=500, blank=True)

    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        # Shows "KFC Corporation · Marina" in Django Admin
        return f"{self.company.name} · {self.name}"


# ─────────────────────────────────────────────────────────────────────
# Level 3: TERMINAL
# One physical POS device (iPad, register, kiosk).
# Belongs to one Restaurant — and through that, to one Company.
# Carries the API token used to authenticate sync requests.
# ─────────────────────────────────────────────────────────────────────
class Terminal(models.Model):
    """One row per physical POS install. Issues an API token used by that
    install to authenticate sync requests.

    Tokens are SHA-256 hashed before storage. We never store the plaintext —
    if an admin needs to retrieve it, they have to generate a new one.
    This is the same model Stripe uses for API keys.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    # ← The link UPWARDS to Restaurant.
    # related_name="terminals" means you can do: marina.terminals.all()
    restaurant = models.ForeignKey(
        Restaurant, on_delete=models.CASCADE, related_name="terminals"
    )

    name = models.CharField(
        max_length=100,
        help_text="e.g. 'Front counter', 'Bar terminal', 'Drive-thru'"
    )

    # The hash of the API token — NEVER the plaintext.
    # db_index=True because every API request looks up by this.
    token_hash = models.CharField(max_length=64, db_index=True, editable=False)

    # First few chars of the token, shown in admin UI for identification.
    # Not secret — you can't authenticate with just the prefix.
    token_prefix = models.CharField(
        max_length=12, editable=False,
        help_text="First few chars of the token, for identification only",
    )

    is_active = models.BooleanField(default=True)
    last_seen_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        # Shows "KFC Corporation · Marina · Counter" in admin
        return f"{self.restaurant.company.name} · {self.restaurant.name} · {self.name}"

    # ─────────────────────────────────────────────────────────────────
    # DRF AUTH CONTRACT — THE FIX
    # ─────────────────────────────────────────────────────────────────
    # DRF's IsAuthenticated permission class calls request.user.is_authenticated
    # to decide if a request should pass. Django's built-in User has this
    # property; our Terminal doesn't by default — Django crashes with
    # "Terminal object has no attribute 'is_authenticated'".
    #
    # Hard-coding True is safe: if a Terminal sits in request.user, that means
    # TerminalTokenAuthentication has already validated the bearer token AND
    # confirmed the whole terminal/restaurant/company chain is active. So by
    # construction, this Terminal IS authenticated.
    @property
    def is_authenticated(self):
        return True

    @property
    def is_anonymous(self):
        return False

    # ─────────────────────────────────────────────────────────────────
    # CLASSMETHOD: issue_token
    # Called on the class (Terminal.issue_token(...)) because no Terminal
    # exists yet — we're creating one.
    # ─────────────────────────────────────────────────────────────────
    @classmethod
    def issue_token(cls, restaurant, name):
        """Create a new Terminal with a fresh token.
        Returns (terminal, plaintext_token).

        The plaintext is shown to the admin ONCE — never retrievable again.
        """
        # Step 1: Generate a cryptographically secure random token.
        # "gor_" prefix lets us recognize Gorestora tokens at a glance
        # (like Stripe's "sk_live_" or GitHub's "ghp_").
        plaintext = "gor_" + secrets.token_urlsafe(32)

        # Step 2: Hash it (one-way) before storing.
        # If the database leaks, attackers get hashes — useless to them.
        token_hash = hashlib.sha256(plaintext.encode()).hexdigest()

        # Step 3: Save the Terminal row.
        # cls is Terminal here (or a subclass if someone extends it).
        terminal = cls.objects.create(
            restaurant=restaurant,
            name=name,
            token_hash=token_hash,
            token_prefix=plaintext[:8],   # store "gor_xK9m" for display
        )

        # Step 4: Return BOTH — terminal for the DB, plaintext for the admin
        # to copy into the iPad. The plaintext is never stored anywhere else.
        return terminal, plaintext

    # ─────────────────────────────────────────────────────────────────
    # CLASSMETHOD: find_by_token
    # Called on the class because we don't have a Terminal yet — we're
    # searching for one using the token an iPad just sent us.
    # ─────────────────────────────────────────────────────────────────
    @classmethod
    def find_by_token(cls, plaintext):
        """Look up the Terminal that owns this token.
        Returns None if not found, inactive, or if its parent is inactive.
        """
        # Guard: handle empty/None tokens cleanly.
        if not plaintext:
            return None

        # Hash the incoming plaintext using the SAME algorithm as issue_token.
        # Same input → same hash → we can find the match in the DB.
        token_hash = hashlib.sha256(plaintext.encode()).hexdigest()

        try:
            # select_related fetches the restaurant AND company in one SQL
            # query (via JOINs) — avoids the "N+1 query" performance trap.
            #
            # The filter checks ALL THREE levels are active:
            #   - terminal.is_active                       (this device)
            #   - terminal.restaurant.is_active            (this branch)
            #   - terminal.restaurant.company.is_active    (this customer)
            #
            # If ANY level is disabled, the request is rejected.
            # The __ (double underscore) traverses ForeignKey relationships.
            return cls.objects.select_related("restaurant__company").get(
                token_hash=token_hash,
                is_active=True,
                restaurant__is_active=True,
                restaurant__company__is_active=True,
            )
        except cls.DoesNotExist:
            # No row matched — wrong token, or some level is disabled.
            # Returning None is friendlier than letting the exception bubble.
            return None