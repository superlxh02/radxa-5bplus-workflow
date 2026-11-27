// Package web contains the precompiled browser application.
package web

import (
	"embed"
	"io/fs"
)

//go:embed dist
var content embed.FS

// Assets returns the frontend distribution rooted at index.html.
func Assets() fs.FS {
	assets, err := fs.Sub(content, "dist")
	if err != nil {
		panic(err)
	}
	return assets
}
