import Navbar from "./components/Navbar";
import Hero from "./components/Hero";
import Problem from "./components/Problem";
import HowItWorks from "./components/HowItWorks";
import Architecture from "./components/Architecture";
import ReviewExample from "./components/ReviewExample";
import Features from "./components/Features";
import CTASection from "./components/CTASection";
import Footer from "./components/Footer";

export default function Home() {
  return (
    <main className="min-h-screen bg-[var(--bg-primary)]">
      <Navbar />
      <Hero />
      <Problem />
      <HowItWorks />
      <Architecture />
      <ReviewExample />
      <Features />
      <CTASection />
      <Footer />
    </main>
  );
}