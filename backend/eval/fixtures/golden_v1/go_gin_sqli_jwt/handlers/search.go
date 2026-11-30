package handlers

import (
	"net/http"

	"github.com/acme/shop/middleware"
	"github.com/acme/shop/repo"
	"github.com/gin-gonic/gin"
)

type SearchHandler struct {
	catalog *repo.CatalogRepo
}

func (h *SearchHandler) ListProducts(c *gin.Context) {
	claims, err := middleware.ParseSessionToken(c.GetHeader("Authorization"))
	if err != nil {
		c.JSON(http.StatusUnauthorized, gin.H{"error": "unauthorized"})
		return
	}
	keyword := c.Query("q")
	sortBy := c.DefaultQuery("sort_by", "created_at")
	items, err := h.catalog.SearchProducts(c.Request.Context(), keyword, sortBy, claims.TenantID)
	if err != nil {
		c.JSON(http.StatusInternalServerError, gin.H{"error": "query failed"})
		return
	}
	c.JSON(http.StatusOK, gin.H{"items": items, "user": claims.Subject})
}
