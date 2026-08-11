from locust import HttpUser, between, task


class StorefrontUser(HttpUser):
    wait_time = between(0.5, 2.0)

    @task(5)
    def health(self):
        self.client.get("/api/v1/health/", name="/health")

    @task(3)
    def readiness(self):
        self.client.get("/api/v1/health/ready/", name="/health/ready")

    @task(5)
    def products(self):
        self.client.get("/api/v1/products/?page=1", name="/products")

    @task(2)
    def catalogue(self):
        self.client.get(
            "/api/v1/catalogue/categories/tree/", name="/catalogue/categories/tree"
        )

    @task(2)
    def storefront(self):
        self.client.get(
            "/api/v1/storefront/homepage-sections/", name="/storefront/homepage"
        )
