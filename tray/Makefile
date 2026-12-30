CC ?= cc
CFLAGS ?= -std=c99 -O2 -Wall -Wextra
LDLIBS ?= -lX11

all: kitty-dropdown-tray

kitty-dropdown-tray: kitty-dropdown-tray.c
	$(CC) $(CFLAGS) -o $@ $< $(LDLIBS)

clean:
	rm -f kitty-dropdown-tray

.PHONY: all clean
