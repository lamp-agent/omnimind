// Run from a LampOS checkout with the path to the manifest as the sole argument.
// This checks compatibility using the deployment's own parser, without installing
// an extension, invoking endpoints, or passing service configuration.
package main

import (
	"fmt"
	"log"
	"os"

	"github.com/lamp-agent/lampos/pkg/plugin/extension"
)

func main() {
	if len(os.Args) != 2 {
		log.Fatal("expected the path to lamp-extension.yaml")
	}
	buf, err := os.ReadFile(os.Args[1])
	if err != nil {
		log.Fatal(err)
	}
	pkg, err := extension.Parse(buf)
	if err != nil {
		log.Fatal(err)
	}
	fmt.Printf("%s %s accepted by LampOS (%d tools)\n", pkg.ID, pkg.Version, len(pkg.Tools))
}
