import type { Metadata } from "next";
import { Geist_Mono, Plus_Jakarta_Sans } from "next/font/google";

import { AuthProvider } from "@/lib/auth";
import { CartProvider } from "@/lib/cart";
import { ConversationsProvider } from "@/lib/conversations";
import { ToastProvider } from "@/lib/toast";

import "./globals.css";

const jakarta = Plus_Jakarta_Sans({ variable: "--font-jakarta", subsets: ["latin"] });
const geistMono = Geist_Mono({ variable: "--font-geist-mono", subsets: ["latin"] });

export const metadata: Metadata = {
  title: "Twiggy Genie",
  description: "Order food by just saying what you want. Genie respects your diet and allergies and never orders without your yes.",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" className={`${jakarta.variable} ${geistMono.variable} h-full antialiased`}>
      <body className="min-h-full bg-canvas font-sans text-ink">
        <AuthProvider>
          <CartProvider>
            <ConversationsProvider>
              <ToastProvider>{children}</ToastProvider>
            </ConversationsProvider>
          </CartProvider>
        </AuthProvider>
      </body>
    </html>
  );
}
