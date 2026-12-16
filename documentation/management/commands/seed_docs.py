from django.core.management.base import BaseCommand
from django.utils import timezone

from documentation.models import (
    ArticleRelationship,
    DocumentationArticle,
    DocumentationCategory,
)


CATEGORIES = [
    ('Getting Started', 'book-open', 'Learn the basics of Whosestore.'),
    ('Account Management', 'user-cog', 'Registration, login, profile and security.'),
    ('Seller Dashboard', 'layout-dashboard', 'Understand your dashboard and statistics.'),
    ('Links and Profiles', 'link-2', 'Create links and personalise your public profile.'),
    ('Products and Inventory', 'package', 'Create physical, digital and course products.'),
    ('Orders and Customers', 'receipt', 'Manage customer orders and information.'),
    ('Payments and Finance', 'landmark', 'Payments, subaccounts, commission and settlement.'),
    ('Subscriptions and Billing', 'badge-check', 'Plans, upgrades, renewal and expiry.'),
    ('Custom Domains', 'globe', 'Connect your own domain (eligible plans).'),
    ('Sponsored Advertising', 'megaphone', 'Promote products and your store.'),
    ('AI Store Assistant', 'bot', 'Configure and train your AI assistant.'),
    ('Digital Downloads', 'download', 'Upload and deliver downloadable files.'),
    ('Analytics and Reports', 'chart-no-axes-combined', 'Understand your performance.'),
    ('Security and Privacy', 'shield', 'Keep your account and data safe.'),
    ('Troubleshooting', 'life-buoy', 'Fix common problems.'),
    ('Developer Documentation', 'code', 'For developers (no public API yet).'),
]

# Each article: category, title, type, status, featured, official, short, content
ARTICLES = [
    {
        'category': 'Getting Started', 'title': 'Welcome to Whosestore', 'type': 'guide',
        'status': 'published', 'featured': True, 'official': True,
        'short': 'Whosestore is a creator and seller platform: build a link-in-bio profile, sell physical and digital products, and talk to customers with an AI assistant.',
        'content': '<h2>What is Whosestore?</h2><p>Whosestore lets creators and sellers build a public storefront with profile links, physical and digital products, order management, and an AI Store Assistant.</p><h2>Where to start</h2><ol><li>Create your account and set up your profile.</li><li>Add links and products to your store.</li><li>Share your Whosestore URL with customers.</li></ol><blockquote>Need help? Browse the categories in this documentation centre.</blockquote>',
    },
    {
        'category': 'Getting Started', 'title': 'How Whosestore Works', 'type': 'guide',
        'status': 'published', 'official': True,
        'short': 'A store is a profile. You add links and products, buyers browse and pay, and you manage everything from your dashboard.',
        'content': '<h2>The model</h2><p>Every seller has a <strong>profile</strong> that acts as their store. Your public page lives at <code>/your-username/</code>.</p><h2>Core loop</h2><ol><li>Set up your profile and branding.</li><li>Add links and products.</li><li>Buyers browse, chat and check out.</li><li>You fulfil orders and track sales.</li></ol>',
    },
    {
        'category': 'Account Management', 'title': 'Creating and Securing Your Account', 'type': 'guide',
        'status': 'published', 'official': True,
        'short': 'Register, verify your email, and keep your account secure.',
        'content': '<h2>Register</h2><ol><li>Open the registration page.</li><li>Choose an account type (creator, professional or buyer).</li><li>Confirm your email address.</li></ol><h2>Security</h2><ul><li>Use a unique password.</li><li>Never share your login or API keys.</li><li>Review your store contact details regularly.</li></ul>',
    },
    {
        'category': 'Seller Dashboard', 'title': 'Understanding Your Dashboard', 'type': 'guide',
        'status': 'published', 'official': True,
        'short': 'Your dashboard is the home for links, products, sales, messages, billing and settings.',
        'content': '<h2>Sections</h2><ul><li><strong>Bio Links</strong> — manage the links on your public page.</li><li><strong>Products &amp; Store</strong> — create and edit products.</li><li><strong>Sales &amp; Orders</strong> — track orders and revenue.</li><li><strong>Messages &amp; AI</strong> — chat and AI settings.</li><li><strong>Settings &amp; Billing</strong> — profile, payments and plan.</li></ul>',
    },
    {
        'category': 'Links and Profiles', 'title': 'Creating and Managing Links', 'type': 'guide',
        'status': 'published', 'official': True,
        'short': 'Add, reorder and remove the links shown on your public profile.',
        'content': '<h2>Add a link</h2><ol><li>Open <strong>Dashboard → Bio Links</strong>.</li><li>Add a title and URL, and choose an icon.</li><li>Reorder by dragging or setting order.</li></ol><h2>Tips</h2><ul><li>Keep the most important links first.</li><li>Free plans have a link limit; upgrade for more.</li></ul>',
    },
    {
        'category': 'Products and Inventory', 'title': 'Adding a Physical Product', 'type': 'guide',
        'status': 'published', 'official': True,
        'short': 'Create a physical product with images, price, stock and optional colour/size options.',
        'content': '<h2>Create a product</h2><ol><li>Open <strong>Dashboard → Products</strong>.</li><li>Choose <strong>Add product</strong> and select the physical type.</li><li>Add a title, description, price and images.</li><li>Set stock and, if needed, colour or size options.</li></ol><h2>Images</h2><p>You can upload multiple images; the first is used as the thumbnail.</p>',
    },
    {
        'category': 'Products and Inventory', 'title': 'Creating a Digital Product', 'type': 'guide',
        'status': 'published', 'official': True,
        'short': 'Upload a file and sell it as a secure download after payment.',
        'content': '<h2>Steps</h2><ol><li>Add a product and choose the digital type.</li><li>Upload your file.</li><li>Set a price (or make it free).</li></ol><h2>Delivery</h2><p>After a successful payment the buyer receives a secure download link tied to their order.</p>',
    },
    {
        'category': 'Orders and Customers', 'title': 'Managing Orders', 'type': 'guide',
        'status': 'published', 'official': True,
        'short': 'View order details, update fulfilment and track shipments.',
        'content': '<h2>Order statuses</h2><ul><li>Pending, Paid, Processing, Shipped, Out for delivery, Delivered, Cancelled.</li></ul><h2>Actions</h2><p>Open an order to see buyer details, update fulfilment status and add tracking information for physical products.</p>',
    },
    {
        'category': 'Payments and Finance', 'title': 'Understanding Payments and Settlement', 'type': 'guide',
        'status': 'published', 'official': True,
        'short': 'A customer payment, the seller allocation, and a bank settlement are separate events.',
        'content': '<h2>Three separate events</h2><ul><li><strong>Customer payment</strong> — the buyer pays successfully.</li><li><strong>Seller allocation</strong> — the platform splits the amount (commission and seller share).</li><li><strong>Bank settlement</strong> — the seller\'s share is paid out to their bank account.</li></ul><blockquote>A successful payment does not mean the money has already reached your bank. Settlement timing depends on the payment provider.</blockquote>',
    },
    {
        'category': 'Payments and Finance', 'title': 'Setting Up Your Payout Account', 'type': 'guide',
        'status': 'published', 'official': True,
        'short': 'Connect a bank account so your share of sales can be settled to you.',
        'content': '<h2>Onboarding</h2><ol><li>Open <strong>Dashboard → Settings → Payments</strong>.</li><li>Select your country and bank, then enter your account number.</li><li>Confirm the resolved account name.</li><li>The system creates a payment subaccount for your store.</li></ol><blockquote>Bank changes require administrator review. Payout transfers are processed through the approved administrator workflow.</blockquote>',
    },
    {
        'category': 'Subscriptions and Billing', 'title': 'Plans and Upgrading', 'type': 'guide',
        'status': 'published', 'official': True,
        'short': 'Free, Pro and Business plans unlock different limits and features.',
        'content': '<h2>Plans</h2><ul><li><strong>Free</strong> — core features with product and link limits.</li><li><strong>Pro</strong> — more products, advanced analytics, coupons and email collection.</li><li><strong>Business</strong> — custom domains, team management and higher limits.</li></ul><h2>Upgrade</h2><p>Open <strong>Subscription</strong> to upgrade. Activation happens after the payment is verified.</p>',
    },
    {
        'category': 'Custom Domains', 'title': 'Connecting a Custom Domain', 'type': 'guide',
        'status': 'published', 'featured': True, 'official': True,
        'short': 'Eligible sellers can connect a domain they own so their storefront loads on their own address.',
        'content': '<h2>Who can use custom domains?</h2><p>Custom domains are available to sellers on an eligible plan. Free sellers see an upgrade notice.</p><h2>Steps</h2><ol><li>Open <strong>Dashboard → Custom Domain</strong>.</li><li>Enter a hostname such as <code>www.example.com</code> (no <code>https://</code> or path).</li><li>Add the displayed DNS TXT ownership record at your DNS provider.</li><li>Click <strong>Check DNS record</strong> to verify ownership.</li><li>Once DNS is verified, the SSL certificate is provisioned automatically and the domain becomes active.</li></ol><blockquote>DNS changes can take a few minutes to propagate.</blockquote>',
    },
    {
        'category': 'Sponsored Advertising', 'title': 'Creating a Sponsored Campaign', 'type': 'guide',
        'status': 'published', 'official': True,
        'short': 'Promote a product or your store in sponsored placements.',
        'content': '<h2>Steps</h2><ol><li>Open <strong>Dashboard → Sponsored ads</strong>.</li><li>Choose a placement and package (or a CPC search campaign).</li><li>Pay from your ad balance or via checkout.</li><li>Approved campaigns appear in the placement until they expire.</li></ol><blockquote>Ads are labelled as sponsored and may require moderation before going live.</blockquote>',
    },
    {
        'category': 'AI Store Assistant', 'title': 'Understanding the AI Store Assistant', 'type': 'guide',
        'status': 'published', 'featured': True, 'official': True,
        'short': 'The AI assistant answers buyer questions using your store knowledge and saved questions.',
        'content': '<h2>What it does</h2><p>The AI Store Assistant replies to buyer questions in chat, using your saved questions and answers, store FAQs, and product information.</p><h2>Training it</h2><ul><li>Add store knowledge and FAQs.</li><li>Save question-and-answer pairs for common questions.</li></ul><blockquote>The assistant only answers from the knowledge you provide.</blockquote>',
    },
    {
        'category': 'Digital Downloads', 'title': 'How Digital Delivery Works', 'type': 'guide',
        'status': 'published', 'official': True,
        'short': 'Buyers receive a secure, order-bound download link after payment.',
        'content': '<h2>Delivery</h2><p>Each paid order gets a unique download token. The buyer can re-download from their buyer portal.</p><h2>Troubleshooting</h2><p>If a download fails, confirm the order is paid and the file is still attached to the product.</p>',
    },
    {
        'category': 'Analytics and Reports', 'title': 'Reading Your Reports', 'type': 'guide',
        'status': 'published', 'official': True,
        'short': 'Understand sales, revenue and link clicks from your dashboard.',
        'content': '<h2>Metrics</h2><ul><li><strong>Sales</strong> — paid orders.</li><li><strong>Revenue</strong> — confirmed payments.</li><li><strong>Link clicks</strong> — visits to your links.</li></ul><blockquote>Figures reflect confirmed events; pending payments are not counted as revenue.</blockquote>',
    },
    {
        'category': 'Security and Privacy', 'title': 'Keeping Your Store Safe', 'type': 'guide',
        'status': 'published', 'official': True,
        'short': 'Protect your account, payments and customer data.',
        'content': '<h2>Good practice</h2><ul><li>Use a strong, unique password.</li><li>Never share API keys or login details.</li><li>Keep your store contact information current.</li><li>Report suspicious activity to support.</li></ul>',
    },
    {
        'category': 'Troubleshooting', 'title': 'Common Problems and Fixes', 'type': 'guide',
        'status': 'published', 'official': True,
        'short': 'Quick fixes for login, uploads, payments and domains.',
        'content': '<h2>Login issues</h2><p>Reset your password and confirm your email.</p><h2>Image not showing</h2><p>Check the file type and size, then re-upload.</p><h2>Domain not loading</h2><p>Confirm DNS records and SSL status in the Custom Domain page.</p>',
    },
    {
        'category': 'Developer Documentation', 'title': 'Developer Introduction', 'type': 'guide',
        'status': 'published', 'official': True,
        'short': 'Whosestore does not currently expose a public API for external developers.',
        'content': '<h2>Public API status</h2><p>Whosestore does not currently provide a public REST API for external developers. This section will be expanded if and when a public API is released.</p><blockquote>Do not rely on internal or undocumented endpoints.</blockquote>',
    },
    # Community examples (not official) — demonstrate problem/solution relationship.
    {
        'category': 'Troubleshooting', 'title': 'My custom domain is not loading', 'type': 'problem',
        'status': 'published', 'official': False,
        'short': 'Community report: storefront does not load on a newly connected domain.',
        'content': '<h2>What happens</h2><p>After adding a domain, visiting it shows a connection error or the default Whosestore page.</p><h2>What I tried</h2><ul><li>Confirmed the domain format.</li><li>Checked DNS propagation.</li></ul>',
    },
    {
        'category': 'Custom Domains', 'title': 'Fix a custom domain that is not loading', 'type': 'solution',
        'status': 'published', 'official': False,
        'short': 'Community solution: verify DNS and SSL status step by step.',
        'content': '<h2>Steps</h2><ol><li>Re-check the ownership TXT record.</li><li>Wait for DNS propagation.</li><li>Use <strong>Check DNS record</strong> again.</li><li>Confirm SSL status becomes active.</li></ol>',
    },
    # Drafts (unverified / not implemented)
    {
        'category': 'Orders and Customers', 'title': 'Understanding Refunds', 'type': 'guide',
        'status': 'draft', 'official': True,
        'short': 'Draft — refund workflow is not verified.',
        'content': '<p>This article is a draft pending verification of the refund workflow.</p>',
    },
    {
        'category': 'Developer Documentation', 'title': 'API Endpoints', 'type': 'guide',
        'status': 'draft', 'official': True,
        'short': 'Draft — no public API exists yet.',
        'content': '<p>Draft: no public API endpoints are available.</p>',
    },
]


class Command(BaseCommand):
    help = 'Seed initial documentation categories and articles.'

    def handle(self, *args, **options):
        cats = {}
        for order, (name, icon, desc) in enumerate(CATEGORIES):
            cat, _ = DocumentationCategory.objects.get_or_create(
                slug=name.lower().replace(' ', '-'),
                defaults={'name': name, 'icon': icon, 'description': desc, 'display_order': order},
            )
            cats[name] = cat
        for order, art in enumerate(ARTICLES):
            cat = cats[art['category']]
            status = art['status']
            published_at = timezone.now() if status == 'published' else None
            DocumentationArticle.objects.update_or_create(
                category=cat,
                slug=art['title'].lower().replace(' ', '-'),
                defaults={
                    'title': art['title'],
                    'article_type': art.get('type', 'guide'),
                    'short_description': art['short'],
                    'content': art['content'],
                    'status': status,
                    'is_official': art.get('official', False),
                    'is_featured': art.get('featured', False),
                    'display_order': order,
                    'published_at': published_at,
                },
            )
        # Link the community solution to the problem it resolves.
        problem = DocumentationArticle.objects.filter(slug='my-custom-domain-is-not-loading').first()
        solution = DocumentationArticle.objects.filter(slug='fix-a-custom-domain-that-is-not-loading').first()
        if problem and solution:
            ArticleRelationship.objects.get_or_create(
                source=solution, related=problem,
                relation_type=ArticleRelationship.RELATION_RESOLVES,
            )
        self.stdout.write(self.style.SUCCESS('Documentation seeded.'))