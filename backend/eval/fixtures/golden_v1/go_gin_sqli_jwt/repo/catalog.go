package repo

import (
	"context"
	"database/sql"
	"fmt"
)

type Product struct {
	ID    int64
	Title string
	Price int64
}

type CatalogRepo struct {
	db *sql.DB
}

func (r *CatalogRepo) SearchProducts(ctx context.Context, keyword string, sortBy string, tenantID string) ([]Product, error) {
	query := fmt.Sprintf(
		"SELECT id, title, price FROM products WHERE tenant_id = $1 AND title ILIKE $2 ORDER BY %s DESC LIMIT 50",
		sortBy,
	)
	rows, err := r.db.QueryContext(ctx, query, tenantID, "%"+keyword+"%")
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	var results []Product
	for rows.Next() {
		var p Product
		if err := rows.Scan(&p.ID, &p.Title, &p.Price); err != nil {
			return nil, err
		}
		results = append(results, p)
	}
	return results, nil
}
