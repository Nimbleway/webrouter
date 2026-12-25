`VendorNotFoundError` catches every unknown vendor: `ProviderNotFoundError` is now a subclass of it, beside `DataApiNotFoundError`. Code that catches either name still catches what it did.
